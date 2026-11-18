"""持续身份管理使用临时SQLite验收认证、幂等、版本与跨身份隔离。"""

import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from agent_bot.admin.config import AdminConfig
from agent_bot.admin.routes import install_admin
from agent_bot.integrations.tagged_memory_store import TaggedMemoryStore
from agent_bot.settings import DatabaseParams

TOKEN = "offline-autonomy-admin-password"
ROOT = Path(__file__).resolve().parents[2]
HEADERS = {"Authorization": "Bearer " + TOKEN}
BODY = {
    "owner": {"bot_id": "10001", "sender_id": "10002", "session_id": "offline", "scene": "private"},
    "identity": {"name": "持续身份"},
}


@pytest.fixture
async def autonomy_api(tmp_path, admin_store, admin_runtime):
    """显式从仓库初始化隔离库，避免读取开发机器旧editable包的SQL资源。"""
    params = DatabaseParams(backend="sqlite", sqlite_path=str(tmp_path / "autonomy.db"))
    script = ROOT / "sql/agent_bot_init.sqlite.sql"
    with sqlite3.connect(params.sqlite_path) as connection:
        connection.executescript(script.read_text("utf-8"))
    admin_runtime.tagged_memory_store = TaggedMemoryStore(
        params, secret=admin_runtime.config.chat_session_secret.get_secret_value()
    )
    app = FastAPI()
    install_admin(app, admin_store, admin_runtime, AdminConfig(token=TOKEN))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline"
    ) as client:
        yield client


async def test_autonomy_requires_admin_and_rejects_unknown_permissions(autonomy_api):
    """管理认证覆盖读取、写入、暂停和评估；任意工具不能混入动作白名单。"""
    api = autonomy_api
    for method, path in (
        ("GET", "/profiles"),
        ("GET", "/profiles/unknown/conversations"),
        ("GET", "/profiles/unknown/experiences"),
        ("POST", "/profiles/unknown/experiences/unknown/decision"),
        ("POST", "/profiles"),
        ("POST", "/pause"),
        ("POST", "/profiles/unknown/evaluate"),
    ):
        response = await api.request(method, "/api/v1/autonomy" + path)
        assert response.status_code == 401
    bad = await api.post(
        "/api/v1/autonomy/profiles",
        headers=HEADERS,
        json={**BODY, "policy": {"allowed_actions": ["shell"]}},
    )
    assert bad.status_code == 422
    assert "shell" not in bad.text


async def test_experience_routes_preserve_policy_and_reject_missing_source(autonomy_api):
    """经验入口沿用身份权限，策略开关持久化；不能通过反馈创建不存在的经验。"""
    created = await autonomy_api.post('/api/v1/autonomy/profiles', headers=HEADERS,
        json={**BODY, 'policy': {'experience_learning': True}})
    assert created.status_code == 201
    profile = created.json()
    assert profile['policy']['experience_learning'] is True
    path = '/api/v1/autonomy/profiles/' + profile['id'] + '/experiences'
    assert (await autonomy_api.get(path, headers=HEADERS)).json() == []
    missing = await autonomy_api.post(path + '/' + 'a' * 32 + '/decision', headers=HEADERS,
        json={'expected_revision': 1, 'decision': 'useful'})
    assert missing.status_code == 404
    invalid = await autonomy_api.post(path + '/' + 'a' * 32 + '/decision', headers=HEADERS,
        json={'expected_revision': 1, 'decision': 'execute'})
    assert invalid.status_code == 422


async def test_profile_idempotency_revision_and_cross_profile_task_isolation(autonomy_api):
    """重复认领不覆盖设定，陈旧编辑明确冲突，另一身份不能审核本身份的任务。"""
    api = autonomy_api
    root = "/api/v1/autonomy/profiles"
    created = await api.post(root, headers=HEADERS, json=BODY)
    assert created.status_code == 201
    first = created.json()
    assert first["policy"]["paused"] is True
    again = await api.post(root, headers=HEADERS, json={**BODY, "identity": {"name": "不得覆盖"}})
    assert again.json() == first
    path = root + "/" + first["id"]
    patched = await api.patch(
        path, headers=HEADERS, json={"expected_revision": 1, "identity": {"name": "已确认新名称"}}
    )
    assert patched.status_code == 200 and patched.json()["revision"] == 2
    stale = await api.patch(
        path, headers=HEADERS, json={"expected_revision": 1, "identity": {"name": "陈旧覆盖"}}
    )
    assert stale.status_code == 409
    task = await api.post(
        path + "/tasks",
        headers=HEADERS,
        json={"request_id": "same-request", "goal": "等待重启后继续"},
    )
    assert task.status_code == 201
    paged = await api.get(path + '/tasks?page=1&limit=10', headers=HEADERS)
    assert paged.status_code == 200
    assert paged.json()['total'] == 1 and paged.json()['items'][0]['id'] == task.json()['id']
    assert (await api.get(path + '/tasks?page=2&limit=10', headers=HEADERS)).json() == {
        'items': [], 'total': 1,
    }
    for query in ('page=0', 'page=1&after=old', 'page=1&limit=101'):
        assert (await api.get(path + '/tasks?' + query, headers=HEADERS)).status_code == 422
    other = await api.post(
        root, headers=HEADERS, json={**BODY, "owner": {**BODY["owner"], "sender_id": "10003"}}
    )
    foreign = await api.post(
        root + "/" + other.json()["id"] + "/tasks/" + task.json()["id"] + "/decision",
        headers=HEADERS,
        json={"expected_revision": 1, "approve": False},
    )
    assert foreign.status_code == 404
    assert (await api.get(path + "/tasks", headers=HEADERS)).json()[0]["status"] == "pending"
    assert (await api.post("/api/v1/autonomy/pause", headers=HEADERS)).status_code == 204
    assert all(row["policy"]["paused"] for row in (await api.get(root, headers=HEADERS)).json())


async def test_event_source_validation_and_audit_are_persistent(autonomy_api):
    """第三方资料不能请求任务，入站原文以幂等事件保存且审计可追踪。"""
    api = autonomy_api
    profile = (await api.post("/api/v1/autonomy/profiles", headers=HEADERS, json=BODY)).json()
    path = "/api/v1/autonomy/profiles/" + profile["id"]
    event = {"event_id": "event", "text": "整理部署资料", "occurred_at": "2026-11-03T04:00:00Z"}
    bad = await api.post(
        path + "/events",
        headers=HEADERS,
        json={**event, "task_requested": True, "source": "third_party"},
    )
    assert bad.status_code == 422
    assert (await api.post(path + "/events", headers=HEADERS, json=event)).status_code == 201
    assert (await api.post(path + "/events", headers=HEADERS, json=event)).status_code == 201
    audit = (await api.get(path + "/audit", headers=HEADERS)).json()
    assert [row["kind"] for row in audit["items"]].count("episode_ingested") == 1
    assert (await api.get(path + "/tasks?limit=101", headers=HEADERS)).status_code == 422


async def test_conversations_restore_sources_checkpoints_and_stable_pagination(
    autonomy_api, tmp_path,
):
    """数据库中的来源和步骤恢复为只读对话，按创建时间翻页且不混入另一身份。"""
    api = autonomy_api
    root = '/api/v1/autonomy/profiles'
    profile = (await api.post(root, headers=HEADERS, json=BODY)).json()
    path = root + '/' + profile['id']
    event = {'event_id': 'source', 'text': '请核对升级结果',
             'occurred_at': '2026-11-03T04:00:00Z'}
    await api.post(path + '/events', headers=HEADERS, json=event)
    task = (await api.post(path + '/tasks', headers=HEADERS, json={
        'request_id': 'conversation', 'goal': '核对后汇报',
        'steps': [{'action': 'report', 'text': '检查完成'}],
    })).json()
    # 用持久检查点模拟worker已提交，不在管理HTTP请求中执行或伪造模型调用。
    with sqlite3.connect(tmp_path / 'autonomy.db') as connection:
        document = json.loads(connection.execute(
            'SELECT document_json FROM agent_bot_autonomy_task WHERE id=?', (task['id'],)
        ).fetchone()[0])
        document.update(cursor=1, outputs=[{'text': '迁移核对完成', 'queued': False}])
        connection.execute("UPDATE agent_bot_autonomy_task SET status='succeeded',document_json=? "
                           'WHERE id=?', (json.dumps(document), task['id']))
    first = (await api.get(path + '/conversations?limit=1', headers=HEADERS)).json()
    assert first['items'][0]['task']['outputs'] == [{'text': '迁移核对完成', 'queued': False}]
    assert first['items'][0]['task']['status'] == 'succeeded'
    assert 'lease_token' not in first['items'][0]['task']
    assert first['next_before']
    second = (await api.get(path + '/conversations', headers=HEADERS,
                            params={'before': first['next_before'], 'limit': 1})).json()
    assert second['items'][0]['episode']['text'] == event['text']
    assert second['next_before'] is None
    other = (await api.post(root, headers=HEADERS, json={
        **BODY, 'owner': {**BODY['owner'], 'sender_id': '10003'},
    })).json()
    foreign = await api.get(root + '/' + other['id'] + '/conversations', headers=HEADERS,
                            params={'before': first['next_before']})
    assert foreign.json() == {'items': [], 'next_before': None}
    assert (await api.get(path + '/conversations?limit=51', headers=HEADERS)).status_code == 422


async def test_conversations_never_expose_expired_episode_text(autonomy_api, tmp_path):
    """即使后台未整理墓碑，对话读取也隐藏过期原文和摘要。"""
    api = autonomy_api
    profile = (await api.post('/api/v1/autonomy/profiles', headers=HEADERS, json=BODY)).json()
    path = '/api/v1/autonomy/profiles/' + profile['id']
    await api.post(path + '/events', headers=HEADERS, json={
        'event_id': 'expired', 'text': '到期后不可暴露的原文',
        'occurred_at': '2026-11-03T04:00:00Z',
    })
    with sqlite3.connect(tmp_path / 'autonomy.db') as connection:
        connection.execute("UPDATE agent_bot_autonomy_episode SET expires_at='2000-01-01'")
    response = await api.get(path + '/conversations', headers=HEADERS)
    assert response.status_code == 200
    assert response.json()['items'][0]['source_expired'] is True
    assert response.json()['items'][0]['episode'] is None
    assert '到期后不可暴露的原文' not in response.text


async def test_manual_research_collects_saved_feedback_without_model(autonomy_api):
    """暂停时显式研究已存对话，一次反馈可预览并应用，不经过后台模型。"""
    profile = (await autonomy_api.post('/api/v1/autonomy/profiles', headers=HEADERS, json={
        'owner': {'channel': 'local', 'agent_key': 'local', 'participant_id': 'human',
                  'session_id': 'local'}, 'identity': {'name': '助手'},
    })).json()
    path = '/api/v1/autonomy/profiles/' + profile['id']
    await autonomy_api.post(path + '/messages', headers=HEADERS,
                            json={'request_id': 'direct', 'text': '请简洁一点'})
    assert (await autonomy_api.post(path + '/evolution/research')).status_code == 401
    preview = await autonomy_api.post(path + '/evolution/research', headers=HEADERS)
    assert preview.status_code == 200
    research = preview.json()['research']
    assert research['after']['verbosity'] == -1
    applied = await autonomy_api.post(path + '/evolution', headers=HEADERS,
        json={'expected_revision': research['revision'], 'preview_key': research['preview_key']})
    assert applied.status_code == 200
    assert applied.json()['traits']['verbosity'] == -1


async def test_jobs_management_pagination_details_and_cancel(autonomy_api, tmp_path):
    """网页运维继承认证，摘要和详情不泄露授权快照或租约，取消后旧回执不能提交。"""
    from agent_bot.database import database_connector
    from agent_bot.jobs.contracts import JobCommand, JobScope
    from agent_bot.jobs.store import JobStore

    params = DatabaseParams(backend='sqlite', sqlite_path=str(tmp_path / 'autonomy.db'))
    store = JobStore(params, connect=database_connector(params))
    scope = JobScope(bot_id='10001', sender_id='10002', session_id='offline', scene='private',
        request_id='one', model='model:1', agent_code='helper',
        system_prompt='internal-system-prompt-never-publish',
        execution_context={'tools': ['read_url'], 'mcp_tools': {}})
    job = await store.create(scope, JobCommand(
        action='create', prompt='整理资料', delay_seconds=60))
    path = '/api/v1/jobs/' + job.id
    assert (await autonomy_api.get('/api/v1/jobs')).status_code == 401
    assert (await autonomy_api.get(path)).status_code == 401
    response = await autonomy_api.post(path + '/cancel', json={'expected_status': 'PENDING'})
    assert response.status_code == 401
    page = await autonomy_api.get('/api/v1/jobs?page=1&limit=1&status=PENDING', headers=HEADERS)
    assert page.status_code == 200
    assert page.json()['total'] == 1
    assert page.json()['items'][0]['agent_code'] == 'helper'
    assert 'internal-system-prompt' not in page.text and 'execution_context' not in page.text
    assert (await autonomy_api.get('/api/v1/jobs?page=0', headers=HEADERS)).status_code == 422
    detail = await autonomy_api.get(path, headers=HEADERS)
    assert detail.json()['job']['prompt'] == '整理资料'
    assert 'lease_token' not in detail.text and 'system_prompt' not in detail.text
    cancelled = await autonomy_api.post(path + '/cancel', headers=HEADERS,
                                       json={'expected_status': 'PENDING'})
    assert cancelled.status_code == 200 and cancelled.json()['status'] == 'CANCELLED'
    assert (await autonomy_api.post(path + '/cancel', headers=HEADERS,
                                  json={'expected_status': 'PENDING'})).status_code == 409
    page = await autonomy_api.get('/api/v1/jobs?status=PENDING', headers=HEADERS)
    assert page.json()['total'] == 0
    assert (await autonomy_api.get('/api/v1/jobs/invalid', headers=HEADERS)).status_code == 422


async def test_job_management_running_cancel_invalidates_attempt(autonomy_api, tmp_path):
    """活动取消沿用真实租约，HTTP详情不泄露令牌，迟到结果不能覆盖取消。"""
    from datetime import datetime, timedelta, timezone

    from agent_bot.database import database_connector
    from agent_bot.jobs.contracts import JobCommand, JobScope
    from agent_bot.jobs.store import JobStore

    params = DatabaseParams(backend='sqlite', sqlite_path=str(tmp_path / 'autonomy.db'))
    now = [datetime.now(timezone.utc)]
    store = JobStore(params, connect=database_connector(params), clock=lambda: now[0])
    scope = JobScope(bot_id='10001', sender_id='10002', session_id='offline', scene='private',
                     request_id='running', model='model:1', system_prompt='private-system')
    job = await store.create(scope, JobCommand(action='create', prompt='执行中', delay_seconds=1))
    now[0] += timedelta(seconds=2)
    claim = await store.claim_due()
    path = '/api/v1/jobs/' + job.id
    detail = await autonomy_api.get(path, headers=HEADERS)
    assert len(detail.json()['attempts']) == 1
    assert claim.lease_token not in detail.text
    assert (await autonomy_api.post(path + '/cancel', headers=HEADERS,
        json={'expected_status': 'PENDING'})).status_code == 409
    assert (await autonomy_api.post(path + '/cancel', headers=HEADERS,
        json={'expected_status': 'RUNNING'})).status_code == 200
    assert not await store.finish(job.id, lease_token=claim.lease_token, result='迟到结果')
    assert (await autonomy_api.get(path, headers=HEADERS)).json()['job']['status'] == 'CANCELLED'


async def test_job_management_can_stop_successful_recurring_series(autonomy_api, tmp_path):
    """管理员可从成功历史停止整个周期，原成功结果和已投递记录保留。"""
    from datetime import datetime, timedelta, timezone

    from agent_bot.database import database_connector
    from agent_bot.jobs.contracts import JobCommand, JobScope
    from agent_bot.jobs.store import JobStore

    params = DatabaseParams(backend='sqlite', sqlite_path=str(tmp_path / 'autonomy.db'))
    now = [datetime.now(timezone.utc)]
    store = JobStore(params, connect=database_connector(params), clock=lambda: now[0])
    scope = JobScope(bot_id='10001', sender_id='10002', session_id='offline', scene='private',
                     request_id='recurring', model='model:1')
    job = await store.create(scope, JobCommand(
        action='create', prompt='每天早安', delay_seconds=1, repeat_interval_seconds=86400))
    now[0] += timedelta(seconds=1)
    record = await store.claim_due()
    await store.finish(job.id, lease_token=record.lease_token, result='早安')
    await store.acknowledge('10001', job.id)
    path = '/api/v1/jobs/' + job.id
    detail = (await autonomy_api.get(path, headers=HEADERS)).json()
    assert detail['job']['repeatEnabled'] and detail['job']['repeatIntervalSeconds'] == 86400
    assert [row['status'] for row in detail['history']] == ['SUCCEEDED']
    assert detail['next_run_at'] is not None
    page = (await autonomy_api.get('/api/v1/jobs', headers=HEADERS)).json()
    assert len(page['items']) == 1
    assert page['items'][0]['id'] == job.id
    assert page['items'][0]['execution_count'] == 1
    assert page['items'][0]['pending_count'] == 1
    assert page['items'][0]['status'] == 'SUCCEEDED'
    response = await autonomy_api.post(path + '/cancel', headers=HEADERS,
                                       json={'expected_status': 'SUCCEEDED'})
    assert response.status_code == 200
    assert response.json()['status'] == 'SUCCEEDED' and not response.json()['repeatEnabled']
    page = (await autonomy_api.get('/api/v1/jobs', headers=HEADERS)).json()
    assert all(not row['repeat_enabled'] for row in page['items'])
    assert len(page['items']) == 1 and page['items'][0]['status'] == 'CANCELLED'
    assert [row['status'] for row in (await autonomy_api.get(path, headers=HEADERS)
                                      ).json()['history']] == ['SUCCEEDED']


async def test_recurring_job_history_is_one_paginated_plan(autonomy_api, tmp_path):
    """周期执行归入一条计划，筛选与分页按计划计数，详情保留每次结果。"""
    from datetime import datetime, timedelta, timezone

    from agent_bot.database import database_connector
    from agent_bot.jobs.contracts import JobCommand, JobScope
    from agent_bot.jobs.store import JobStore

    params = DatabaseParams(backend='sqlite', sqlite_path=str(tmp_path / 'autonomy.db'))
    now = [datetime(2026, 11, 16, tzinfo=timezone.utc)]
    store = JobStore(params, connect=database_connector(params), clock=lambda: now[0])
    scope = JobScope(bot_id='10001', sender_id='10002', session_id='offline', scene='private',
                     request_id='series', model='model:1')
    first = await store.create(scope, JobCommand(
        action='create', prompt='每分钟检查', delay_seconds=1, repeat_interval_seconds=60))
    execution_ids = []
    for index in range(2):
        now[0] += timedelta(seconds=1 if index == 0 else 60)
        execution = await store.claim_due()
        execution_ids.append(execution.id)
        await store.finish(execution.id, lease_token=execution.lease_token,
                           result=f'第{index + 1}次结果')
        await store.acknowledge('10001', execution.id)
    await store.create(scope.model_copy(update={'request_id': 'other'}), JobCommand(
        action='create', prompt='一次性检查', delay_seconds=60))

    page1 = (await autonomy_api.get('/api/v1/jobs?page=1&limit=1', headers=HEADERS)).json()
    page2 = (await autonomy_api.get('/api/v1/jobs?page=2&limit=1', headers=HEADERS)).json()
    assert page1['total'] == page2['total'] == 2
    assert page1['items'][0]['prompt'] == '一次性检查'
    assert page2['items'][0]['id'] == first.id
    assert page2['items'][0]['execution_count'] == 2
    assert page2['items'][0]['pending_count'] == 1
    assert (await autonomy_api.get('/api/v1/jobs?status=SUCCEEDED',
                                   headers=HEADERS)).json()['total'] == 1
    assert (await autonomy_api.get('/api/v1/jobs?status=PENDING',
                                   headers=HEADERS)).json()['total'] == 1
    detail = (await autonomy_api.get('/api/v1/jobs/' + execution_ids[1],
                                     headers=HEADERS)).json()
    assert detail['job']['id'] == first.id
    assert [row['id'] for row in detail['history']] == execution_ids
    assert [row['result'] for row in detail['history']] == ['第1次结果', '第2次结果']
    assert detail['next_run_at'] is not None
    assert {row['job_id'] for row in detail['attempts']} == set(execution_ids)
