"""WebUI 替身验证本机二维码桥接，不启动真实 QQ 或泄露管理凭据。"""

import hashlib
import json

import httpx
import pytest


@pytest.mark.parametrize("scan_only", [False, True])
def test_login_bridge_authenticates_once_and_keeps_secrets_private(
    tmp_path, monkeypatch, scan_only,
):
    """轮询复用服务端凭据，仅返回二维码及状态，在线后移除二维码。"""
    from agent_bot.napcat import webui

    folder = tmp_path / "data/napcat/config"
    folder.mkdir(parents=True)
    (folder / "webui.json").write_text('{"token":"private-local-token"}')
    calls = []
    online = False

    def reply(request):
        """只允许固定回环地址与三种操作，保留鉴权协议的精确断言。"""
        calls.append(request.url.path)
        assert request.url.host == "127.0.0.1" and request.url.port == 6199
        if request.url.path == "/api/auth/login":
            assert json.loads(request.content) == {
                "hash": hashlib.sha256(b"private-local-token.napcat").hexdigest(),
            }
            return httpx.Response(200, json={
                "code": 0, "data": {"Credential": "private-credential"},
            })
        assert request.headers["Authorization"] == "Bearer private-credential"
        if request.url.path == "/api/QQLogin/GetQuickLoginQQ":
            return httpx.Response(200, json={"code": 0, "data": ""})
        if request.url.path == "/api/QQLogin/GetQQLoginInfo":
            return httpx.Response(200, json={"code": 0, "data": {"uin": "123456"}})
        if request.url.path == "/api/QQLogin/SetQuickLoginQQ":
            assert json.loads(request.content) == {"uin": "123456"}
            return httpx.Response(200, json={"code": 0, "data": None})
        return httpx.Response(200, json={"code": 0, "data": {
            "isLogin": online, "coreReady": online, "qrLoginAccepted": False,
            "loginPhase": "ready" if online else "waiting_qrcode",
            "qrcodeurl": "https://txz.qq.com/p?k=offline-qr", "loginError": "",
        }})

    original = httpx.Client
    monkeypatch.setattr(webui.httpx, "Client", lambda **kw: original(
        **kw, transport=httpx.MockTransport(reply),
    ))
    client = webui.NapCatWebUI(tmp_path, 6199, lambda: True)
    client.scan_only = scan_only
    result = client.login()
    assert result.status == "waiting"
    assert result.qr_code_url == "https://txz.qq.com/p?k=offline-qr"
    client.login(refresh=True)
    assert calls.count("/api/QQLogin/RefreshQRcode") == 1
    online = True
    assert client.login(refresh=True).qr_code_url is None
    assert client.login().status == "online"
    assert calls.count("/api/QQLogin/SetQuickLoginQQ") == (0 if scan_only else 1)
    assert calls.count("/api/QQLogin/RefreshQRcode") == 1
    assert calls.count("/api/auth/login") == 1
    assert "private" not in repr(result)
    assert client.auto_login_configured


def test_existing_auto_login_account_is_not_overwritten(tmp_path, monkeypatch):
    """已有后台账号配置优先，默认记住本次账号不能覆盖用户选择。"""
    from agent_bot.napcat import webui

    folder = tmp_path / "data/napcat/config"
    folder.mkdir(parents=True)
    (folder / "webui.json").write_text('{"token":"private-local-token"}')
    calls = []

    def reply(request):
        """模拟已登录另一个账号，但后台已经明确选择默认账号。"""
        calls.append(request.url.path)
        if request.url.path == "/api/auth/login":
            data = {"Credential": "private-credential"}
        elif request.url.path == "/api/QQLogin/CheckLoginStatus":
            data = {"isLogin": True, "coreReady": True}
        elif request.url.path == "/api/QQLogin/GetQuickLoginQQ":
            data = "654321"
        else:
            raise AssertionError("Existing account must not be changed")
        return httpx.Response(200, json={"code": 0, "data": data})

    original = httpx.Client
    monkeypatch.setattr(webui.httpx, "Client", lambda **kw: original(
        **kw, transport=httpx.MockTransport(reply),
    ))
    assert webui.NapCatWebUI(tmp_path, 6199, lambda: True).login().status == "online"
    assert "/api/QQLogin/SetQuickLoginQQ" not in calls


def test_login_bridge_reads_each_isolated_instance_config(tmp_path, monkeypatch):
    """多账号扫码读取所属账号目录的 WebUI 密钥，不能误用共享目录。"""
    from agent_bot.napcat import webui

    instance = tmp_path / "data/napcat/accounts/12345678"
    folder = instance / "config"
    folder.mkdir(parents=True)
    (folder / "webui.json").write_text('{"token":"isolated-local-token"}')

    def reply(request):
        """只模拟固定认证与等待扫码状态。"""
        if request.url.path == "/api/auth/login":
            assert json.loads(request.content)["hash"] == hashlib.sha256(
                b"isolated-local-token.napcat"
            ).hexdigest()
            return httpx.Response(200, json={"code": 0, "data": {"Credential": "credential"}})
        return httpx.Response(200, json={"code": 0, "data": {
            "isLogin": False, "coreReady": False, "qrLoginAccepted": False,
            "loginPhase": "waiting_qrcode", "qrcodeurl": "https://txz.qq.com/p?isolated=1",
            "loginError": "",
        }})

    original = httpx.Client
    monkeypatch.setattr(webui.httpx, "Client", lambda **kw: original(
        **kw, transport=httpx.MockTransport(reply),
    ))
    result = webui.NapCatWebUI(tmp_path, 6199, lambda: True, instance).login()
    assert result.status == "waiting"
    assert result.qr_code_url == "https://txz.qq.com/p?isolated=1"


def test_multi_account_login_refuses_wrong_qq_before_remembering(tmp_path, monkeypatch):
    """扫错账号不能显示在线或保存成此卡片的自动登录账号。"""
    from agent_bot.napcat import webui

    folder = tmp_path / "data/napcat/config"
    folder.mkdir(parents=True)
    (folder / "webui.json").write_text('{"token":"private-local-token"}')

    def reply(request):
        """只模拟已登录另一个 QQ，不允许调用保存账号接口。"""
        if request.url.path == "/api/auth/login":
            data = {"Credential": "private-credential"}
        elif request.url.path == "/api/QQLogin/CheckLoginStatus":
            data = {"isLogin": True, "coreReady": True}
        elif request.url.path == "/api/QQLogin/GetQQLoginInfo":
            data = {"uin": "23456789"}
        else:
            raise AssertionError("Wrong account must not be remembered")
        return httpx.Response(200, json={"code": 0, "data": data})

    original = httpx.Client
    monkeypatch.setattr(webui.httpx, "Client", lambda **kw: original(
        **kw, transport=httpx.MockTransport(reply),
    ))
    client = webui.NapCatWebUI(tmp_path, 6199, lambda: True)
    client.account_id = "12345678"
    with pytest.raises(webui.WebUIError, match="扫码账号与登记的 QQ 号码不一致"):
        client.login()
    assert not client.auto_login_configured


def test_login_bridge_refuses_unowned_listener_without_network(tmp_path):
    """所属进程已停止时不能把本地凭据交给后来占用同端口的程序。"""
    from agent_bot.napcat.webui import NapCatWebUI, WebUIError

    with pytest.raises(WebUIError):
        NapCatWebUI(tmp_path, 6199, lambda: False).login()


def test_webui_error_does_not_echo_upstream_secrets(tmp_path, monkeypatch):
    """上游正文或异常可能含凭据，只公开项目固定文案。"""
    from agent_bot.napcat import webui

    folder = tmp_path / "data/napcat/config"
    folder.mkdir(parents=True)
    (folder / "webui.json").write_text('{"token":"private-local-token"}')
    original = httpx.Client
    monkeypatch.setattr(webui.httpx, "Client", lambda **kw: original(
        **kw, transport=httpx.MockTransport(lambda _: httpx.Response(
            200, json={"code": -1, "message": "private-local-token"},
        )),
    ))
    with pytest.raises(webui.WebUIError) as error:
        webui.NapCatWebUI(tmp_path, 6199, lambda: True).login()
    assert "private" not in str(error.value)


def test_login_bridge_transitions_after_confirm_before_onebot_core_ready(tmp_path, monkeypatch):
    """手机确认的 initializing 独立于扫码等待阶段，核心就绪后才判定在线。"""
    from agent_bot.napcat import webui

    folder = tmp_path / "data/napcat/config"
    folder.mkdir(parents=True)
    (folder / "webui.json").write_text('{"token":"private-local-token"}')
    phase = {"value": "initializing"}

    def reply(request):
        """模拟 QQ 已确认但 OneBot 核心尚未发布 selfInfo 的短暂窗口。"""
        if request.url.path == "/api/auth/login":
            data = {"Credential": "private-credential"}
        elif request.url.path == "/api/QQLogin/CheckLoginStatus":
            online = phase["value"] == "ready"
            data = {"isLogin": online, "coreReady": online,
                    "qrLoginAccepted": phase["value"] == "initializing",
                    "loginPhase": phase["value"], "qrcodeurl": "", "loginError": ""}
        elif request.url.path == "/api/QQLogin/GetQQLoginInfo":
            data = {"uin": "12345678", "online": False}
        else:
            raise AssertionError(request.url.path)
        return httpx.Response(200, json={"code": 0, "data": data})

    original = httpx.Client
    monkeypatch.setattr(webui.httpx, "Client", lambda **kw: original(
        **kw, transport=httpx.MockTransport(reply),
    ))
    client = webui.NapCatWebUI(tmp_path, 6199, lambda: True)
    client.scan_only = True
    client.account_id = "12345678"
    assert client.login().status == "connecting"
    phase["value"] = "ready"
    assert client.login().status == "online"


@pytest.mark.parametrize("phase", ["qrcode_scanned", "initializing"])
@pytest.mark.parametrize("server_code", [168, 999])
def test_scan_failure_overrides_scanned_phase_without_returning_private_details(
    tmp_path, monkeypatch, phase, server_code,
):
    """真实 QQ 拒绝可能保留已扫码阶段，错误必须显示且不能泄漏上游账号或凭据。"""
    from agent_bot.napcat import webui

    folder = tmp_path / "data/napcat/config"
    folder.mkdir(parents=True)
    (folder / "webui.json").write_text('{"token":"private-local-token"}')
    failed = False

    def reply(request):
        """按先扫码后收到拒绝回调复现错误被 scanned 掩盖的顺序。"""
        if request.url.path == "/api/auth/login":
            data = {"Credential": "private-credential"}
        elif request.url.path == "/api/QQLogin/CheckLoginStatus":
            error = "登录失败: " + json.dumps([1, {
                "account": "private-account", "serverErrorCode": server_code,
                "message": "private upstream data", "token": "private-secret",
            }])
            data = {"isLogin": False, "coreReady": False, "loginPhase": phase,
                    "qrLoginAccepted": phase == "initializing",
                    "loginError": error if failed else ""}
        else:
            raise AssertionError("失败或等待确认时不能读取 QQ 资料或保存快速登录账号")
        return httpx.Response(200, json={"code": 0, "data": data})

    original = httpx.Client
    monkeypatch.setattr(webui.httpx, "Client", lambda **kw: original(
        **kw, transport=httpx.MockTransport(reply),
    ))
    client = webui.NapCatWebUI(tmp_path, 6199, lambda: True)
    client.scan_only = True
    client.account_id = "12345678"
    assert client.login().status == ("scanned" if phase == "qrcode_scanned" else "connecting")
    failed = True
    result = client.login()
    assert result.status == "error" and result.qr_code_url is None
    assert "private" not in repr(result)
    assert bool("168" in result.message) == (server_code == 168)
    assert not client.auto_login_configured


@pytest.mark.parametrize("error, expected", [
    ("二维码已过期，请刷新", "二维码已过期，请刷新二维码后重新扫码。"),
    ("登录失败: private malformed response",
     "QQ 登录失败，请检查手机 QQ 的登录提示，处理后重新扫码。"),
])
def test_login_error_messages_are_fixed_for_expired_and_unrecognized_responses(error, expected):
    """到期提示保留可操作原因，未知响应也不能原样回显。"""
    from agent_bot.napcat.webui import login_error_message

    assert login_error_message(error) == expected
