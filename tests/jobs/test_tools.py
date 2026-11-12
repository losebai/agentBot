"""通过真实 QQ 授权上下文验证任务工具及批次副作用边界。"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from tests.jobs.test_store import scope

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority, ToolCall
from agent_bot.agent.errors import AgentError
from agent_bot.agent.tools.runtime import BoundTools
from agent_bot.jobs.tools import JobTools
from agent_bot.models import ChatContext, ChatMessage
from agent_bot.services.chat_tools import ChatToolContext


def context(**changes):
    """认证层创建的完整 QQ 上下文，不由模型提供。"""
    return ChatToolContext(
        **{
            "session_id": "session-1",
            "user_id": "10002",
            "allowed_tools": frozenset({"job"}),
            "bot_user_id": "10001",
            "chat_context": ChatContext(
                botId="10001",
                senderId="10002",
                groupId="10003",
                scene="group",
            ),
            **changes,
        }
    )


def request():
    """构造没有预设的真实 Agent 请求，系统消息来自宿主。"""
    return AgentRequest(
        model="offline-model",
        session_id="session-1",
        request_id="request-1",
        prompt="稍后提醒",
        messages=(ChatMessage(role="system", content="角色快照"),),
    )


def snapshot():
    """这里只替换目录解析边界，工具仍使用真实实现。"""
    return SimpleNamespace(
        agent=None, mcps=(), resolved=SimpleNamespace(
            model=SimpleNamespace(alias="offline-model", reference="model:31")
        )
    )


def call(command):
    """普通群提醒显式选择当前发言人，所有者身份仍由宿主提供。"""
    if command.get('action') == 'create':
        command = {'mentionTarget': 'self', **command}
    return ToolCall(call_id="call-1", name="job", arguments={"command": command})


async def test_bound_job_uses_host_identity_and_idempotency(job_store):
    """不同工具调用编号重放同一请求时返回原任务。"""
    session = JobTools(job_store).bind(snapshot(), request(), context(), ExecutionAuthority(
        entry="qq", allowed_tools=("job",)
    ))
    tool = call({"action": "create", "prompt": "稍后提醒", "delaySeconds": 1})
    first = json.loads((await session.call(tool)).content)["jobs"][0]
    second = json.loads(
        (await session.call(tool.model_copy(update={"call_id": "call-2"}))).content
    )["jobs"][0]
    assert first["id"] == second["id"]
    assert first["botId"] == "10001" and first["senderId"] == "10002"
    assert "system_prompt" not in first and "model" not in first
    assert len(await job_store.list_owned(scope())) == 1


async def test_new_job_persists_the_resolved_model_identity(job_store, job_clock):
    """延时任务保存本次解析出的模型身份，供应商重命名或旧别名变化不改变执行目标。"""
    session = JobTools(job_store).bind(snapshot(), request(), context(), ExecutionAuthority(
        entry="qq", allowed_tools=("job",)
    ))
    await session.call(call({"action": "create", "prompt": "稍后提醒", "delaySeconds": 1}))
    job_clock[0] += timedelta(seconds=1)
    claimed = await job_store.claim_due()
    assert claimed.model == "model:31"


async def test_job_tool_creates_and_cancels_a_daily_series(job_store):
    """模型通过原授权工具创建每日周期，返回公开调度信息且不泄露宿主快照。"""
    session = JobTools(job_store).bind(snapshot(), request(), context(), ExecutionAuthority(
        entry='qq', allowed_tools=('job',),
    ))
    tool = call({'action': 'create', 'prompt': '每天早安',
                 'runAt': '2026-10-13T08:00:00+08:00', 'repeatIntervalSeconds': 86400})
    created = json.loads((await session.call(tool)).content)['jobs'][0]
    assert created['scheduleId'] == created['id'] and created['repeatEnabled']
    assert created['repeatIntervalSeconds'] == 86400
    assert 'system_prompt' not in created and 'execution_context' not in created
    cancelled = json.loads((await session.call(call({
        'action': 'cancel', 'jobId': created['id'],
    }))).content)['jobs'][0]
    assert not cancelled['repeatEnabled'] and cancelled['status'] == 'CANCELLED'


@pytest.mark.parametrize(
    "changes",
    [
        {"allowed_tools": frozenset()},
        {"session_id": "another"},
        {"user_id": "99999"},
        {"chat_context": None},
    ],
)
def test_job_context_cannot_cross_identity(job_store, changes):
    """绑定前确认令牌上下文、会话和 sender 一致。"""
    with pytest.raises(AgentError):
        JobTools(job_store).bind(
            snapshot(), request(), context(**changes), ExecutionAuthority(entry="qq")
        )


async def test_batch_prevalidation_rejects_semantic_error_before_creation(job_store):
    """语法合法但动作混杂的后一项，在前一项创建任务之前失败。"""
    session = JobTools(job_store).bind(snapshot(), request(), context(), ExecutionAuthority(
        entry="qq", allowed_tools=("job",)
    ))
    bound = BoundTools(session.definitions, {"job": session.call})
    valid = call({"action": "create", "prompt": "有效", "delaySeconds": 1})
    invalid = call(
        {"action": "create", "prompt": "非法", "delaySeconds": 1, "runAt": "2026-10-13T10:00:00Z"}
    )
    with pytest.raises(AgentError, match="AGENT_TOOL_ARGUMENTS_INVALID"):
        for item in (valid, invalid):
            bound.validate(item)
    assert await job_store.list_owned(scope()) == ()


async def test_tool_get_bounds_full_result_with_explicit_truncation(job_store):
    """完整结果留在数据库，模型上下文只拿到明确标记的截断内容。"""
    session = JobTools(job_store).bind(snapshot(), request(), context(), ExecutionAuthority(
        entry="qq", allowed_tools=("job",)
    ))
    value = await session.call(call({"action": "create", "prompt": "正文", "delaySeconds": 1}))
    id = json.loads(value.content)["jobs"][0]["id"]
    job_store.clock = lambda: datetime(2026, 10, 13, tzinfo=timezone.utc)
    job = await job_store.claim_due()
    await job_store.finish(id, lease_token=job.lease_token, result="长正文" * 20000)
    result = await session.call(call({"action": "get", "jobId": id}))
    assert len(result.content) <= 32000
    assert json.loads(result.content)["truncated"] is True
    assert len((await job_store.get(scope(), id)).result) == 60000


async def test_scheduled_job_keeps_role_and_personality_snapshot(job_store, job_clock):
    """重启执行使用创建时的角色与人格，不读取后来变更的预设。"""
    preset = snapshot()
    preset.agent = SimpleNamespace(
        system_prompt="原角色", personality_prompt="原人格", tools=("job",)
    )
    session = JobTools(job_store).bind(preset, request(), context(), ExecutionAuthority(
        entry="qq", allowed_tools=("job",)
    ))
    await session.call(call({"action": "create", "prompt": "提醒", "delaySeconds": 1}))
    preset.agent.personality_prompt = "修改后的人格"
    job_clock[0] += timedelta(seconds=1)
    restored = await job_store.claim_due()
    assert restored.system_prompt == "【角色设定】\n原角色\n\n【人格设定】\n原人格"
    assert restored.model == "model:31"


async def test_creation_persists_only_granted_tools_and_no_credentials(job_store, job_clock):
    """创建时不补发联网或知识权限，角色绑定的远程服务只保留授权白名单。"""
    preset = snapshot()
    preset.mcps = (SimpleNamespace(code="search", allowed_tools=("lookup",),
                                  credential="never-persist"),)
    authority = ExecutionAuthority(entry="qq", allowed_tools=("job", "bot_config_get"),
                                   allowed_mcp_services=("search",))
    session = JobTools(job_store).bind(preset, request(), context(), authority)
    await session.call(call({"action": "create", "prompt": "稍后执行", "delaySeconds": 1}))
    job_clock[0] += timedelta(seconds=1)
    restored = await job_store.claim_due()
    assert set(restored.execution_context.tools) == {"job", "bot_config_get"}
    assert restored.execution_context.mcp_tools == {"search": ("lookup",)}
    assert "never-persist" not in restored.execution_context.model_dump_json()
