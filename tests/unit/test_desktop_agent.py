"""桌面同时托管两个真实离线HTTP进程，验证机器人停止不会带走智能体。"""

import sys
import threading
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from agent_bot.desktop import DesktopController


def child_command(name: str, *, handshake: str | None = None) -> list[str]:
    """只启动临时FastAPI，端口由系统分配，不访问QQ、生产数据库或模型。"""
    code = (
        "import sys\n"
        + ("if sys.platform == 'win32': assert sys.stdin.read(1) == 'G'\n"
           if handshake else "")
        + "from fastapi import FastAPI\n"
        "from agent_bot.desktop import serve\n"
        "app = FastAPI()\n"
        "@app.get('/')\n"
        f"def status(): return {{'service': '{name}'}}\n"
        "serve(app, '127.0.0.1', 0)\n"
    )
    return [sys.executable, '-c', code, *([handshake] if handshake else [])]


def test_desktop_robot_stop_restart_keeps_agent_pid_and_http(tmp_path):
    """同级Job分别回收，机器人多次停止和重启后智能体原进程仍可用，关窗才退出。"""
    urls, statuses = [], []
    desktop = DesktopController(
        tmp_path, child_command('robot', handshake='--desktop-managed-child'),
        statuses.append, urls.append,
        agent_command=child_command('agent', handshake='--desktop-agent-child'),
    )
    try:
        desktop.restart()
        assert desktop.agent.url and desktop.backend.url, statuses
        agent, robot = desktop.agent, desktop.backend
        assert agent.process.pid != robot.process.pid
        desktop.stop_robot()
        assert robot.process.poll() == 0
        assert agent.process.poll() is None
        assert urls[-1] == agent.url
        with httpx.Client(trust_env=False) as client:
            assert client.get(agent.url).json() == {'service': 'agent'}
        desktop.restart()
        assert desktop.agent is agent and agent.process.poll() is None
        assert desktop.backend.process.pid != robot.process.pid
        next_robot = desktop.backend
        desktop.restart_agent()
        assert agent.process.poll() == 0
        assert next_robot.process.poll() is None
        assert desktop.agent.process.pid != agent.process.pid
        desktop.show_robot()
        assert urls[-1] == next_robot.url
        desktop.show_agent()
        assert urls[-1] == desktop.agent.url
    finally:
        desktop.stop()
    assert desktop.agent.process.poll() == 0
    assert desktop.backend.process.poll() == 0


@pytest.mark.parametrize('autonomy,external', [(True, False), (False, True), (False, False)])
def test_desktop_child_bootstrap_selects_service_without_duplicate_worker(
    monkeypatch, tmp_path, autonomy, external,
):
    """隔离初始化和网络，验证真实子入口分别装配智能体或机器人及调度归属。"""
    from agent_bot import bootstrap, desktop, first_run
    from agent_bot.admin.config import AdminConfig
    from agent_bot.autonomy import host

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'stdin', StringIO('G'))
    monkeypatch.setattr(sys, 'stdout', Mock())
    monkeypatch.setattr(sys, 'stderr', Mock())
    prepare = Mock()
    monkeypatch.setattr(first_run, 'prepare_first_run', prepare)
    monkeypatch.setattr(AdminConfig, 'from_environment', Mock(return_value=object()))
    stored = SimpleNamespace(config=SimpleNamespace(host='127.0.0.1', port=8765))
    monkeypatch.setattr(bootstrap, 'load_startup_settings', Mock(return_value=stored))
    robot_app = SimpleNamespace(state=SimpleNamespace(runtime=SimpleNamespace()))
    create_robot = Mock(return_value=robot_app)
    supervisor = Mock()
    monkeypatch.setitem(sys.modules, 'agent_bot.application',
                        SimpleNamespace(create_application=create_robot))
    monkeypatch.setitem(sys.modules, 'agent_bot.napcat.supervisor',
                        SimpleNamespace(NapCatSupervisor=supervisor))
    create_agent = Mock(return_value=object())
    monkeypatch.setattr(host, 'create_host', create_agent)
    serve = Mock()
    monkeypatch.setattr(desktop, 'serve', serve)

    assert desktop.run_backend(autonomy=autonomy, external_autonomy=external) == 0
    prepare.assert_called_once_with(tmp_path, enable_managed_napcat=False)
    if autonomy:
        create_robot.assert_not_called()
        supervisor.assert_not_called()
        create_agent.assert_called_once_with(local_only=False)
        serve.assert_called_once_with(create_agent.return_value, '127.0.0.1', 0)
    else:
        create_agent.assert_not_called()
        create_robot.assert_called_once()
        assert robot_app.state.runtime.autonomy_enabled is not external
        serve.assert_called_once_with(robot_app, '127.0.0.1', 8765,
                                      napcat=supervisor.return_value)


@pytest.mark.parametrize('flag,autonomy,external', [
    ('--desktop-child', False, False),
    ('--desktop-managed-child', False, True),
    ('--desktop-agent-child', True, False),
])
def test_windows_executable_dispatches_owned_children(monkeypatch, flag, autonomy, external):
    """发布EXE共用入口必须识别私有分支，避免落到普通CLI重复启动机器人。"""
    import runpy

    from agent_bot import desktop

    entry = Path(__file__).resolve().parents[2] / 'tools' / 'windows_entry.py'
    namespace = runpy.run_path(str(entry))
    monkeypatch.setattr(sys, 'argv', ['taobot-cli.exe', flag])
    monkeypatch.setattr(desktop, 'prepare_directory', Mock())
    child = Mock(return_value=0)
    monkeypatch.setattr(desktop, 'run_backend', child)
    assert namespace['main']() == 0
    child.assert_called_once_with(autonomy=autonomy, external_autonomy=external)


def test_robot_crash_opens_surviving_agent(tmp_path):
    """机器人意外退出后自动切换到仍在运行的智能体，不能停留在失效网页。"""
    opened = threading.Event()
    urls = []

    def open_url(url):
        """由监视线程通知，无固定睡眠轮询。"""
        urls.append(url)
        opened.set()

    desktop = DesktopController(tmp_path, child_command('robot'), lambda _: None, open_url,
                                agent_command=child_command('agent'))
    try:
        desktop.restart()
        opened.clear()
        desktop.backend.process.terminate()
        assert opened.wait(timeout=10)
        assert urls[-1] == desktop.agent.url
        assert desktop.agent.process.poll() is None
    finally:
        desktop.stop()


def test_robot_start_failure_preserves_agent_and_exposes_diagnostics(tmp_path):
    """机器人启动失败不撤销已启动智能体，用户仍可从桌面菜单访问。"""
    statuses, urls = [], []
    desktop = DesktopController(tmp_path, [sys.executable, '-c', 'raise SystemExit(1)'],
                                statuses.append, urls.append, agent_command=child_command('agent'))
    try:
        desktop.restart()
        assert desktop.agent.process.poll() is None
        assert '后端启动失败' in statuses[-1]
        desktop.show_agent()
        assert urls[-1] == desktop.agent.url
    finally:
        desktop.stop()


def test_close_during_agent_startup_reaps_agent_without_starting_robot(tmp_path):
    """智能体先启动，初始化期间关闭桌面必须撤销等待并清理唯一已创建进程。"""
    started = threading.Event()

    def status(message):
        """使用真实启动阶段通知同步关闭。"""
        if 'agent-waiting' in message:
            started.set()

    code = ("import sys\n"
            "print('AGENT_BOT_DESKTOP_STAGE \"agent-waiting\"', flush=True)\nsys.stdin.read()")
    desktop = DesktopController(tmp_path, child_command('robot'), status, lambda _: None,
                                agent_command=[sys.executable, '-c', code])
    starter = threading.Thread(target=desktop.restart)
    starter.start()
    try:
        assert started.wait(timeout=10)
    finally:
        desktop.stop()
        starter.join(timeout=10)
    assert not starter.is_alive()
    assert desktop.backend is None
    assert desktop.agent.process.poll() == 0
