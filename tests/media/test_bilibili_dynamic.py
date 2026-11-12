"""图文动态的整批媒体授权、真实上传协议和持久防重发验证。"""

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.materials.test_store import material_database, materials  # noqa: F401
from tests.unit.test_bilibili import account, store  # noqa: F401

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority, ToolCall
from agent_bot.agent.errors import AgentError
from agent_bot.agent.tools.langchain import LangChainTools
from agent_bot.agent.tools.runtime import ToolRuntime
from agent_bot.media.contracts import MediaOwner, MediaScope
from agent_bot.media.errors import MediaError
from agent_bot.plugins.bilibili.client import BilibiliClient
from agent_bot.plugins.bilibili.service import BilibiliService
from agent_bot.plugins.bilibili.tools import BilibiliTools
from agent_bot.services.chat.routing import ChatRouteSelector
from media.test_inputs import picture
from media.test_store import storage

OWNER = MediaOwner(entry='admin', session_id='admin_dynamic-test')


@pytest.mark.parametrize('changes', [
    {'text': ' '}, {'text': '文' * 2001}, {'image_asset_ids': []},
    {'image_asset_ids': ['a' * 32] * 10}, {'image_asset_ids': ['a' * 32] * 2},
    {'image_asset_ids': ['https://example.org/image.png']}, {'uid': '999'},
    {'image_material_ids': ['b' * 32]},
    {'image_asset_ids': [], 'image_material_ids': ['b' * 32] * 2},
    {'image_asset_ids': [], 'image_material_ids': ['b' * 32] * 10},
    {'image_asset_ids': [], 'image_material_ids': ['https://example.org/image.png']},
])
def test_dynamic_parameters_reject_unbounded_or_external_inputs(changes):
    """模型只能提供有界正文与本地图片 ID，不能替换账号或上传来源。"""
    from pydantic import ValidationError

    from agent_bot.plugins.bilibili.contracts import DynamicPublishArguments

    with pytest.raises(ValidationError):
        DynamicPublishArguments.model_validate({
            'text': '今天的照片', 'image_asset_ids': ['a' * 32], **changes,
        })


async def test_dynamic_uploads_images_in_order_and_reuses_success(
    store, media_database, agent_params, tmp_path, media_clock,  # noqa: F811
):
    """使用真实媒体归属和 SQLite 操作记录，成功重入不重复上传或发布。"""
    from agent_bot.plugins.bilibili.contracts import DynamicPublishArguments

    await store.save_account(account())
    requests = []
    def handle(request):
        """按实际 multipart 和 JSON 检查固定源站、CSRF 与图文顺序。"""
        requests.append(request)
        assert request.url.host == 'api.bilibili.com'
        assert 'SESSDATA=test-session' in request.headers['cookie']
        if request.url.path.endswith('/upload_bfs'):
            assert 'multipart/form-data' in request.headers['content-type']
            assert b'name="file_up"' in request.content
            assert b'test-csrf' in request.content
            assert b'daily' in request.content
            number = len(requests)
            return httpx.Response(200, json={'code': 0, 'data': {
                'image_url': f'https://i0.hdslb.com/bfs/new_dyn/{number}.png',
                'image_width': 12, 'image_height': 9,
            }})
        assert request.url.path == '/x/dynamic/feed/create/dyn'
        assert request.url.params['csrf'] == 'test-csrf'
        payload = json.loads(request.content)['dyn_req']
        assert payload['scene'] == 2
        assert payload['content']['contents'] == [
            {'raw_text': '今天的照片', 'type': 1, 'biz_id': ''},
        ]
        assert [item['img_src'] for item in payload['pics']] == [
            'https://i0.hdslb.com/bfs/new_dyn/1.png', 'https://i0.hdslb.com/bfs/new_dyn/2.png',
        ]
        assert all(item['img_width'] == 12 and item['img_size'] > 0 for item in payload['pics'])
        return httpx.Response(200, json={'code': 0, 'data': {
            'dyn_id_str': '1234567890123456789', 'result': 0, 'secret': 'never-return',
        }})
    async with storage(media_database, agent_params, tmp_path, media_clock) as media:
        assets = [
            await media.put(owner=OWNER, purpose='input', data=picture(), mime_type='image/png'),
            await media.put(owner=OWNER, purpose='output', data=picture('JPEG'),
                            mime_type='image/jpeg'),
        ]
        args = DynamicPublishArguments(text='今天的照片', image_asset_ids=[a.id for a in assets])
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            service = BilibiliService(store, BilibiliClient(http))
            params = {'owner': OWNER, 'request_id': 'one-publish', 'media_store': media}
            result = await service.write('bilibili_publish_dynamic', args, **params)
            assert await service.write('bilibili_publish_dynamic', args, **params) == result
            media_clock.advance(86401)
            await media.cleanup(media_clock())
            assert await service.write('bilibili_publish_dynamic', args, **params) == result
    assert len(requests) == 3
    assert result == {'dynamic_id': '1234567890123456789',
                      'url': 'https://t.bilibili.com/1234567890123456789', 'status': 'submitted'}
    assert 'test-session' not in json.dumps(result) and 'never-return' not in json.dumps(result)


class NoRemoteTools:
    """只替换远程网络端口，本地运行时保留真实工具绑定、权限和素材读取。"""

    @asynccontextmanager
    async def open(self, *_args, **_kwargs):
        """本地素材发布不依赖远程 MCP。"""
        yield SimpleNamespace(tools=(), warnings=())


async def test_qq_dynamic_publishes_persistent_materials_through_runtime(
    store, materials,  # noqa: F811
):
    """历史素材 ID 经真实工具运行时直接上传原件，不依赖临时资产或向 QQ 重发图片。"""
    owner = MediaOwner(entry='qq', session_id='qq-material-dynamic')
    raw_images = [picture('JPEG'), picture()]
    saved = [await materials.put(owner=owner, name=f'image-{number}', mime_type=mime, data=raw)
             for number, (mime, raw) in enumerate(zip(
                 ('image/jpeg', 'image/png'), raw_images, strict=True,
             ))]
    await store.save_account(account())
    posts = []

    def handle(request):
        """检查真正读取的图片字节及发布顺序，所有平台请求都停留在本地替身。"""
        posts.append(request.url.path)
        if request.url.path.endswith('/upload_bfs'):
            number = len(posts)
            assert raw_images[number - 1] in request.content
            return httpx.Response(200, json={'code': 0, 'data': {
                'image_url': f'https://i0.hdslb.com/bfs/new_dyn/{number}.png',
                'image_width': 12, 'image_height': 9,
            }})
        payload = json.loads(request.content)['dyn_req']
        assert [item['img_src'] for item in payload['pics']] == [
            'https://i0.hdslb.com/bfs/new_dyn/1.png', 'https://i0.hdslb.com/bfs/new_dyn/2.png',
        ]
        assert payload['content']['contents'][0]['raw_text'] == '配上刚刚发的图片'
        return httpx.Response(200, json={'code': 0, 'data': {'dyn_id_str': '123456789'}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        service = BilibiliService(store, BilibiliClient(http))
        name = 'bilibili_publish_dynamic'
        context = SimpleNamespace(user_id='100', session_id=owner.session_id,
                                  allowed_tools={name}, ensure_active=lambda: None)
        bridge = SimpleNamespace(context=AsyncMock(return_value=context))
        runtime = ToolRuntime(NoRemoteTools(), chat_bridge=bridge, material_store=materials,
                              bilibili_tools=BilibiliTools(lambda: service, lambda: {'100'}))
        request = AgentRequest(prompt='配上刚刚发的图片', session_id=owner.session_id,
                               request_id='offline-qq-material-publish')
        snapshot = SimpleNamespace(mcps=(), agent=SimpleNamespace(tools=(name,)))
        authority = ExecutionAuthority(entry='qq', allowed_tools=(name,))
        scope = MediaScope(owner=owner, execution_id='a' * 32, execution_kind='agent')
        async with runtime.open(snapshot, request, authority, media_scope=scope) as bound:
            tools = LangChainTools(bound)
            assert 'image_material_ids' in bound.definitions[0].description
            call = ToolCall(call_id='publish', name=name, arguments={
                'text': request.prompt, 'image_material_ids': [image.id for image in saved],
            })
            result = await tools.call(call)
            assert not result.is_error and not result.attachments
            assert json.loads(result.content)['dynamic_id'] == '123456789'
            assert (await tools.call(call)).content == result.content
            # 令牌所属会话变化后，即使还自称超级用户，也不能继续使用原绑定素材。
            context.session_id = 'different-session'
            with pytest.raises(AgentError, match='AGENT_TOOL_UNAUTHORIZED'):
                await tools.call(call)
    assert posts == ['/x/dynamic/feed/draw/upload_bfs'] * 2 + ['/x/dynamic/feed/create/dyn']


@pytest.mark.parametrize('invalid', ['other_session', 'admin', 'webp', 'file', 'missing'])
async def test_dynamic_materials_validate_whole_batch_before_upload(store, materials, invalid):  # noqa: F811
    """持久素材仍逐项校验当前入口、会话和格式，后项无效不能先上传第一张。"""
    from agent_bot.plugins.bilibili.contracts import DynamicPublishArguments

    owner = MediaOwner(entry='qq', session_id='qq-material-dynamic')
    first = await materials.put(owner=owner, name='first.png', data=picture(),
                                mime_type='image/png')
    source_owner = (MediaOwner(entry='qq', session_id='other') if invalid == 'other_session'
                    else MediaOwner(entry='admin', session_id=owner.session_id)
                    if invalid == 'admin' else owner)
    mime = 'image/webp' if invalid == 'webp' else 'text/plain' if invalid == 'file' else 'image/png'
    data = (picture('WEBP') if invalid == 'webp'
            else b'private file' if invalid == 'file' else picture())
    second = await materials.put(owner=source_owner, name='second', data=data, mime_type=mime)
    await store.save_account(account())
    client = SimpleNamespace(request=AsyncMock())
    store.begin = AsyncMock(wraps=store.begin)
    args = DynamicPublishArguments(text='正文', image_material_ids=[
        first.id, 'f' * 32 if invalid == 'missing' else second.id,
    ])
    with pytest.raises((AgentError, MediaError)):
        await BilibiliService(store, client).write(
            'bilibili_publish_dynamic', args, owner=owner, request_id='invalid-material',
            material_store=materials,
        )
    client.request.assert_not_awaited()
    store.begin.assert_not_awaited()


async def test_dynamic_asset_requests_keep_preexisting_idempotency_key(store):  # noqa: F811
    """升级新增素材参数后，旧成功请求仍命中原防重记录，不能要求文件或再次发布。"""
    from agent_bot.plugins.bilibili.contracts import DynamicPublishArguments

    current = account()
    await store.save_account(current)
    original = {'text': '此前已发布的图文', 'image_asset_ids': ['a' * 32]}
    tool, request_id = 'bilibili_publish_dynamic', 'preexisting-publish'
    signature = json.dumps([current.uid, OWNER.model_dump(), request_id, tool, original],
                           sort_keys=True, ensure_ascii=False)
    key = hashlib.sha256(signature.encode()).hexdigest()
    await store.begin(key, current.uid, tool)
    previous = {'dynamic_id': '123', 'status': 'submitted'}
    await store.complete(key, previous)
    client = SimpleNamespace(request=AsyncMock())
    assert await BilibiliService(store, client).write(
        tool, DynamicPublishArguments.model_validate(original), owner=OWNER, request_id=request_id,
    ) == previous
    client.request.assert_not_awaited()


@pytest.mark.parametrize('bad_kind', ['other_owner', 'corrupt', 'webp'])
async def test_all_dynamic_assets_are_checked_before_first_external_upload(
    store, media_database, agent_params, tmp_path, media_clock, bad_kind,  # noqa: F811
):
    """第二张不合法也必须整批失败，第一张不能先被上传到平台。"""
    from agent_bot.plugins.bilibili.contracts import DynamicPublishArguments

    await store.save_account(account())
    client = SimpleNamespace(request=AsyncMock())
    async with storage(media_database, agent_params, tmp_path, media_clock) as media:
        first = await media.put(owner=OWNER, purpose='input', data=picture(), mime_type='image/png')
        second = await media.put(
            owner=(MediaOwner(entry='admin', session_id='other')
                   if bad_kind == 'other_owner' else OWNER),
            purpose='input', data=b'not-image' if bad_kind == 'corrupt' else picture('WEBP'),
            mime_type='image/webp' if bad_kind == 'webp' else 'image/png',
        )
        args = DynamicPublishArguments(text='正文', image_asset_ids=[first.id, second.id])
        with pytest.raises((MediaError, AgentError)):
            await BilibiliService(store, client).write(
                'bilibili_publish_dynamic', args, owner=OWNER, request_id='invalid',
                media_store=media,
            )
    client.request.assert_not_awaited()


@pytest.mark.parametrize('failure', [
    'network', 'invalid_response', 'invalid_envelope', 'http_500', 'cancel',
])
async def test_uncertain_dynamic_submission_stays_pending_without_resending(
    store, media_database, agent_params, tmp_path, media_clock, failure,  # noqa: F811
):
    """提交响应丢失、结构异常或请求取消都不能用同一请求自动重发。"""
    from agent_bot.plugins.bilibili.contracts import DynamicPublishArguments

    await store.save_account(account())
    posts = []
    def handle(request):
        """图片上传成功后模拟最终发布响应不确定。"""
        posts.append(request.url.path)
        if request.url.path.endswith('/upload_bfs'):
            return httpx.Response(200, json={'code': 0, 'data': {
                'image_url': 'https://i0.hdslb.com/bfs/new_dyn/test.png',
                'image_width': 12, 'image_height': 9,
            }})
        if failure == 'network':
            raise httpx.ReadError('offline', request=request)
        if failure == 'cancel':
            raise asyncio.CancelledError()
        if failure == 'http_500':
            return httpx.Response(500, json={'message': 'offline failure'})
        if failure == 'invalid_envelope':
            return httpx.Response(200, json={})
        return httpx.Response(200, json={'code': 0, 'data': {}})
    async with storage(media_database, agent_params, tmp_path, media_clock) as media:
        asset = await media.put(owner=OWNER, purpose='input', data=picture(), mime_type='image/png')
        args = DynamicPublishArguments(text='正文', image_asset_ids=[asset.id])
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            service = BilibiliService(store, BilibiliClient(http))
            params = {'owner': OWNER, 'request_id': 'uncertain', 'media_store': media}
            if failure == 'cancel':
                with pytest.raises(asyncio.CancelledError):
                    await service.write('bilibili_publish_dynamic', args, **params)
            else:
                with pytest.raises(AgentError, match='BILIBILI_RESULT_UNKNOWN'):
                    await service.write('bilibili_publish_dynamic', args, **params)
            with pytest.raises(AgentError, match='BILIBILI_OPERATION_PENDING'):
                await service.write('bilibili_publish_dynamic', args, **params)
    assert posts == ['/x/dynamic/feed/draw/upload_bfs', '/x/dynamic/feed/create/dyn']


async def test_dynamic_write_tool_rechecks_qq_superuser_and_stays_visible_to_model():
    """新发布工具参与 QQ 路由，但普通群成员不能调用写操作。"""
    assert ChatRouteSelector().select('发布图文', available_tools=(
        'bilibili_publish_dynamic',
    )).chat_tools == ('bilibili_publish_dynamic',)
    service = SimpleNamespace(write=AsyncMock(return_value={'dynamic_id': '123'}))
    context = SimpleNamespace(user_id='200', session_id='qq-test',
                              allowed_tools={'bilibili_publish_dynamic'},
                              ensure_active=lambda: None)
    bridge = SimpleNamespace(context=AsyncMock(return_value=context))
    session = BilibiliTools(lambda: service, lambda: {'100'}).bind(
        SimpleNamespace(session_id='qq-test', request_id='r', attachment_ids=('a' * 32,)),
        ExecutionAuthority(entry='qq', allowed_tools=('bilibili_publish_dynamic',)),
        None, None, bridge,
    )
    plain = BilibiliTools(lambda: service, lambda: {'100'}).bind(
        SimpleNamespace(session_id='qq-test', request_id='r', attachment_ids=()),
        ExecutionAuthority(entry='qq', allowed_tools=('bilibili_publish_dynamic',)),
        None, None, bridge,
    )
    assert session.definitions == plain.definitions
    assert all('a' * 32 not in item.description for item in session.definitions)
    call = ToolCall(call_id='c', name='bilibili_publish_dynamic', arguments={
        'text': '正文', 'image_asset_ids': ['a' * 32],
    })
    with pytest.raises(AgentError, match='AGENT_TOOL_UNAUTHORIZED'):
        await session.call(call)
    service.write.assert_not_awaited()
    context.user_id = '100'
    assert json.loads((await session.call(call)).content)['dynamic_id'] == '123'


async def test_dynamic_total_size_is_checked_before_decoding_or_upload(
    store, media_database, agent_params, tmp_path, media_clock,  # noqa: F811
):
    """单图未超限但整批超过20MiB时，应先报告总量超限而不解析或上传图片。"""
    from agent_bot.plugins.bilibili.contracts import DynamicPublishArguments

    await store.save_account(account())
    client = SimpleNamespace(request=AsyncMock())
    async with storage(media_database, agent_params, tmp_path, media_clock) as media:
        raw = b'x' * (8 * 1024 * 1024)
        assets = [await media.put(owner=OWNER, purpose='input', data=raw, mime_type='image/png')
                  for _ in range(3)]
        args = DynamicPublishArguments(text='正文', image_asset_ids=[item.id for item in assets])
        with pytest.raises(MediaError, match='MEDIA_TOO_LARGE'):
            await BilibiliService(store, client).write(
                'bilibili_publish_dynamic', args, owner=OWNER, request_id='too-big',
                media_store=media,
            )
    client.request.assert_not_awaited()


@pytest.mark.parametrize('url', [123, 'https://attacker.invalid/image.png'])
async def test_invalid_uploaded_image_address_prevents_final_publication(url):
    """上游返回无效图片地址时明确报协议错误，不能继续最终提交。"""
    from agent_bot.plugins.bilibili.contracts import DynamicPublishArguments
    from agent_bot.plugins.bilibili.dynamic import DynamicImage, publish_dynamic

    client = SimpleNamespace(request=AsyncMock(return_value={
        'image_url': url, 'image_width': 12, 'image_height': 9,
    }))
    with pytest.raises(AgentError, match='BILIBILI_INVALID_RESPONSE'):
        await publish_dynamic(client, account(), DynamicPublishArguments(
            text='正文', image_asset_ids=['a' * 32],
        ), (DynamicImage(mime_type='image/png', data=picture()),))
    assert client.request.await_count == 1
