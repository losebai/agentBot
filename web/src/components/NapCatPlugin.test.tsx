import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ApiClient } from '../api';
import { NapCatPlugin } from './NapCatPlugin';
import type { NapCatAccount, NapCatLogin } from '../types';

/** 只模拟本机管理接口，测试不会打开浏览器或访问真实 QQ。 */
function setup() {
  const api = new ApiClient('offline');
  vi.spyOn(api, 'napcatPlugin').mockResolvedValue({ available: true, plugin_enabled: true,
    status: { mode: 'managed', state: 'running', webui_ready: true, error_code: null }, webui_port: 6199 });
  vi.spyOn(api, 'napcatLogin').mockResolvedValue({ status: 'waiting', qr_code_url: 'https://txz.qq.com/p?k=offline' });
  vi.spyOn(api, 'refreshNapcatLogin').mockResolvedValue({ status: 'scanned', qr_code_url: null });
  vi.spyOn(api, 'openNapcatAdmin').mockResolvedValue({ accepted: true });
  return api;
}

it('直接展示二维码和活动端口，通过无参数意图打开浏览器后台', async () => {
  const api = setup();
  render(<NapCatPlugin api={api} />);
  expect(await screen.findByRole('img', { name: 'QQ 登录二维码' })).toBeVisible();
  expect(screen.getByText('6199')).toBeVisible();
  expect(screen.queryByRole('button', { name: '打开登录页' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '打开后台管理界面' }));
  await waitFor(() => expect(api.openNapcatAdmin).toHaveBeenCalledWith());
  await waitFor(() => expect(screen.getByRole('button', { name: '刷新二维码' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: '刷新二维码' }));
  expect(await screen.findByText('已扫码，请在手机上确认登录')).toBeVisible();
  expect(screen.queryByRole('img', { name: 'QQ 登录二维码' })).not.toBeInTheDocument();
});

it('旧版单实例接口返回空账号值时仍沿用原扫码管理', async () => {
  const api = setup();
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: true, plugin_enabled: true,
    status: { mode: 'managed', state: 'running', webui_ready: true, error_code: null },
    webui_port: 6199, accounts: null });
  render(<NapCatPlugin api={api} />);
  expect(await screen.findByRole('img', { name: 'QQ 登录二维码' })).toBeVisible();
  expect(screen.queryByRole('button', { name: '新增账号' })).not.toBeInTheDocument();
});

it('离开配置页取消扫码轮询，并丢弃晚到的二维码', async () => {
  const api = setup();
  let signal: AbortSignal | undefined;
  let complete: ((value: { status: 'waiting'; qr_code_url: string }) => void) | undefined;
  vi.mocked(api.napcatLogin).mockImplementation(value => {
    signal = value;
    return new Promise(resolve => { complete = resolve; });
  });
  const view = render(<NapCatPlugin api={api} />);
  await waitFor(() => expect(complete).toBeDefined());
  view.unmount();
  expect(signal?.aborted).toBe(true);
  await act(async () => complete!({ status: 'waiting', qr_code_url: 'https://txz.qq.com/p?k=late' }));
  expect(screen.queryByRole('img', { name: 'QQ 登录二维码' })).not.toBeInTheDocument();
});

it('登录成功后收起二维码，停止服务后清除活动端口', async () => {
  const api = setup();
  vi.mocked(api.napcatLogin).mockResolvedValue({ status: 'online', qr_code_url: null });
  render(<NapCatPlugin api={api} />);
  expect(await screen.findByText('QQ 已登录')).toBeVisible();
  expect(screen.queryByRole('img', { name: 'QQ 登录二维码' })).not.toBeInTheDocument();
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: true, plugin_enabled: true,
    status: { mode: 'managed', state: 'stopped', webui_ready: false, error_code: null }, webui_port: null });
  await waitFor(() => expect(screen.getByText('未监听')).toBeVisible(), { timeout: 4000 });
  expect(screen.queryByText('QQ 已登录')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '打开后台管理界面' })).toBeDisabled();
});

/** 构造独立的本机正向 WS 账号，不使用真实 QQ 或启动资料。 */
function account(accountId = '12345678', ready = false): NapCatAccount {
  return { account_id: accountId, name: accountId === '12345678' ? '工作号' : '客服号', port: 6199,
    websocket_token_is_set: true, connection_mode: 'forward_ws', scan_login: true,
    websocket_url: `ws://127.0.0.1:${accountId === '12345678' ? 3001 : 3002}/`,
    status: { mode: 'managed', state: ready ? 'running' : 'not_started', webui_ready: ready, error_code: null } };
}

/** 管理快照可随操作更新，用于验证卡片确实跟随后端结果。 */
function setupAccounts(accounts: NapCatAccount[]) {
  const api = setup();
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: true, plugin_enabled: true,
    status: account().status, startup_revision: 'startup-one', connection_read_only: false, accounts });
  return api;
}

/** 从方形卡片打开目标账号扫码弹窗，二维码不在列表中展开。 */
async function openLogin(accountId = '12345678') {
  const card = await screen.findByRole('article', { name: `QQ ${accountId}` });
  fireEvent.click(within(card).getByRole('button', { name: /扫码登录|登录状态/ }));
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(dialog).toBeVisible());
  return dialog;
}

it('独立卡片展示身份，点击图标或编辑按钮打开当前 QQ 配置', async () => {
  const api = setupAccounts([account(), account('23456789')]);
  const start = vi.spyOn(api, 'startNapcatAccount');
  const read = vi.spyOn(api, 'napcatAccountLogin');
  render(<NapCatPlugin api={api} />);
  const card = await screen.findByRole('article', { name: 'QQ 23456789' });
  expect(within(card).getByText('客服号')).toBeVisible();
  expect(within(card).queryByRole('region')).not.toBeInTheDocument();
  expect(start).not.toHaveBeenCalled(); expect(read).not.toHaveBeenCalled();
  fireEvent.click(within(card).getByRole('button', { name: '编辑 QQ 23456789' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByLabelText('23456789 WebSocket 地址')).toHaveValue('ws://127.0.0.1:3002/');
  expect(within(dialog).queryByRole('combobox')).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  fireEvent.click(within(card).getByRole('button', { name: '编辑配置 23456789' }));
  expect(await screen.findByLabelText('23456789 账号备注')).toHaveValue('客服号');
});

it('新增后自动启动扫码，不被待重启连接配置阻止', async () => {
  const api = setupAccounts([]);
  const add = vi.spyOn(api, 'addNapcatAccount').mockImplementation(async () => {
    vi.mocked(api.napcatPlugin).mockResolvedValue({ available: true, plugin_enabled: true,
      status: account().status, accounts: [{ ...account(), connection_restart_required: true }],
      startup_revision: 'startup-two', connection_read_only: false });
    return account();
  });
  const start = vi.spyOn(api, 'startNapcatAccount').mockResolvedValue(account());
  render(<NapCatPlugin api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: '新增账号' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByRole('button', { name: '添加并扫码' })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText('新增 QQ 号码'), { target: { value: '12345678' } });
  fireEvent.click(within(dialog).getByRole('button', { name: '添加并扫码' }));
  await waitFor(() => expect(add).toHaveBeenCalledExactlyOnceWith('12345678', '12345678', 'startup-one'));
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith('12345678'));
  const login = await screen.findByRole('dialog');
  expect(within(login).getByText('可直接扫码登录。机器人接入配置已保存，使用“服务 → 重启后端”生效。')).toBeVisible();
  expect(within(login).getByRole('button', { name: '扫码登录' })).toBeEnabled();
});

it('保存只提交当前 QQ 已编辑字段，密钥留空不覆盖地址和原密钥', async () => {
  const api = setupAccounts([account(), account('23456789')]);
  const update = vi.spyOn(api, 'updateNapcatAccountProfile').mockResolvedValue(account());
  render(<NapCatPlugin api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: '编辑 QQ 12345678' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByLabelText('12345678 WebSocket 密钥')).toHaveValue('');
  expect(within(dialog).getByRole('button', { name: '保存配置' })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText('12345678 账号备注'), { target: { value: '新工作号' } });
  fireEvent.click(within(dialog).getByRole('button', { name: '保存配置' }));
  await waitFor(() => expect(update).toHaveBeenCalledExactlyOnceWith('12345678', { name: '新工作号' }, 'startup-one'));
});

it('点击卡片扫码入口即启动指定 QQ', async () => {
  const api = setupAccounts([account(), account('23456789')]);
  const start = vi.spyOn(api, 'startNapcatAccount').mockResolvedValue(account('23456789'));
  render(<NapCatPlugin api={api} />);
  await openLogin('23456789');
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith('23456789'));
});

it('删除须确认并携带配置版本，成功后仅移除目标卡片', async () => {
  const api = setupAccounts([account(), account('23456789')]);
  const remove = vi.spyOn(api, 'deleteNapcatAccount').mockImplementation(async accountId => {
    vi.mocked(api.napcatPlugin).mockResolvedValue({ available: true, plugin_enabled: true,
      status: account().status, accounts: [account('23456789')], startup_revision: 'startup-two', connection_read_only: false });
    return { deleted: true, account_id: accountId };
  });
  render(<NapCatPlugin api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: '删除 QQ 12345678' }));
  const dialog = await screen.findByRole('dialog'); expect(remove).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: '确认删除' }));
  await waitFor(() => expect(remove).toHaveBeenCalledExactlyOnceWith('12345678', 'startup-one'));
  await waitFor(() => expect(screen.queryByRole('article', { name: 'QQ 12345678' })).not.toBeInTheDocument());
  expect(screen.getByRole('article', { name: 'QQ 23456789' })).toBeVisible();
});

it('删除失败保留账号并在确认框显示错误', async () => {
  const api = setupAccounts([account()]);
  vi.spyOn(api, 'deleteNapcatAccount').mockRejectedValue(new Error('启动配置已被修改，请重新加载。'));
  render(<NapCatPlugin api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: '删除 QQ 12345678' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: '确认删除' }));
  expect(await within(dialog).findByText('启动配置已被修改，请重新加载。')).toBeVisible();
  expect(screen.getByRole('article', { name: 'QQ 12345678' })).toBeVisible();
});

it('掉线账号使用重新扫码接口重建所属实例', async () => {
  const api = setupAccounts([{ ...account(), status: { ...account().status, state: 'stopped' } }]);
  const relogin = vi.spyOn(api, 'reloginNapcatAccount').mockResolvedValue(account());
  render(<NapCatPlugin api={api} />);
  await openLogin();
  await waitFor(() => expect(relogin).toHaveBeenCalledExactlyOnceWith('12345678'));
});

it('旧协议账号须显式准备正向 WS，页面读取不改变旧配置', async () => {
  const api = setupAccounts([{ ...account(), scan_login: false, connection_mode: 'reverse_ws' }]);
  const prepare = vi.spyOn(api, 'prepareNapcatAccountScan').mockResolvedValue({ ...account(), connection_restart_required: true });
  const start = vi.spyOn(api, 'startNapcatAccount').mockResolvedValue(account());
  render(<NapCatPlugin api={api} />);
  const dialog = await openLogin(); expect(prepare).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: '准备扫码登录' }));
  await waitFor(() => expect(prepare).toHaveBeenCalledExactlyOnceWith('12345678', 'startup-one'));
  expect(start).toHaveBeenCalledExactlyOnceWith('12345678');
});

it('扫码账号不匹配时错误只属于对应卡片，仍可显式刷新', async () => {
  const api = setupAccounts([account('12345678', true), account('23456789', true)]);
  vi.spyOn(api, 'napcatAccountLogin').mockImplementation(async accountId => {
    if (accountId === '12345678') throw new Error('扫码账号与登记的 QQ 号码不一致');
    return { status: 'online', qr_code_url: null };
  });
  render(<NapCatPlugin api={api} />); const dialog = await openLogin();
  expect(await within(dialog).findByText('扫码账号与登记的 QQ 号码不一致')).toBeVisible();
  expect(within(dialog).getByRole('button', { name: '刷新二维码' })).toBeEnabled();
  expect(within(screen.getByRole('article', { name: 'QQ 23456789' })).getByText('已登录')).toBeVisible();
});

it('换码取消旧读取，晚到的旧二维码不能覆盖手机确认状态', async () => {
  const api = setupAccounts([account('12345678', true)]);
  let complete: ((value: NapCatLogin) => void) | undefined;
  let oldSignal: AbortSignal | undefined;
  vi.spyOn(api, 'napcatAccountLogin').mockImplementation((_accountId, signal) => {
    oldSignal = signal; return new Promise(resolve => { complete = resolve; });
  });
  const refresh = vi.spyOn(api, 'refreshNapcatAccountLogin').mockResolvedValue({ status: 'scanned', qr_code_url: null });
  const view = render(<NapCatPlugin api={api} />);
  await waitFor(() => expect(complete).toBeDefined()); const dialog = await openLogin();
  fireEvent.click(within(dialog).getByRole('button', { name: '刷新二维码' }));
  await waitFor(() => expect(within(dialog).getByText('已扫码，请在手机上确认登录')).toBeVisible());
  expect(oldSignal?.aborted).toBe(true);
  await act(async () => complete!({ status: 'waiting', qr_code_url: 'https://txz.qq.com/p?old=1' }));
  expect(screen.queryByRole('img', { name: '12345678 QQ 登录二维码' })).not.toBeInTheDocument();
  const refreshSignal = refresh.mock.calls[0][1]; view.unmount(); expect(refreshSignal?.aborted).toBe(true);
});

it('服务停止清除旧二维码并提供重新扫码入口', async () => {
  const current = account('12345678', true); const api = setupAccounts([current]);
  let readSignal: AbortSignal | undefined;
  vi.spyOn(api, 'napcatAccountLogin').mockImplementation(async (_accountId, signal) => {
    readSignal = signal; return { status: 'waiting', qr_code_url: 'https://txz.qq.com/p?active=1' };
  });
  render(<NapCatPlugin api={api} />); const dialog = await openLogin();
  expect(await within(dialog).findByRole('img', { name: '12345678 QQ 登录二维码' })).toBeVisible();
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: true, plugin_enabled: true,
    status: { mode: 'managed', state: 'stopped', webui_ready: false, error_code: null },
    accounts: [{ ...current, status: { ...current.status, state: 'stopped', webui_ready: false } }] });
  await waitFor(() => expect(screen.queryByRole('img', { name: '12345678 QQ 登录二维码' })).not.toBeInTheDocument(), { timeout: 4000 });
  expect(readSignal?.aborted).toBe(true);
  expect(within(dialog).getByRole('button', { name: '重新扫码登录' })).toBeEnabled();
});

it('启动环境只读时禁止新增、编辑密钥和删除', async () => {
  const api = setupAccounts([account()]);
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: true, plugin_enabled: true,
    status: account().status, accounts: [account()], startup_revision: 'startup-one', connection_read_only: true });
  render(<NapCatPlugin api={api} />);
  expect(await screen.findByRole('button', { name: '新增账号' })).toBeDisabled();
  expect(screen.getByRole('button', { name: '删除 QQ 12345678' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '编辑 QQ 12345678' }));
  expect(await screen.findByLabelText('12345678 WebSocket 密钥')).toBeDisabled();
});

it('在线账号保存失败后错误不会被重新读取的登录状态清除', async () => {
  const api = setupAccounts([account('12345678', true)]);
  vi.spyOn(api, 'napcatAccountLogin').mockResolvedValue({ status: 'online', qr_code_url: null });
  vi.spyOn(api, 'updateNapcatAccountProfile').mockRejectedValue(new Error('配置保存失败，请检查权限。'));
  render(<NapCatPlugin api={api} />);
  await waitFor(() => expect(screen.getByRole('article', { name: 'QQ 12345678' })).toHaveTextContent('已登录'));
  fireEvent.click(screen.getByRole('button', { name: '编辑 QQ 12345678' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('12345678 账号备注'), { target: { value: '新备注' } });
  fireEvent.click(within(dialog).getByRole('button', { name: '保存配置' }));
  await waitFor(() => expect(api.napcatAccountLogin).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(within(dialog).getByText('配置保存失败，请检查权限。')).toBeVisible());
  expect(within(dialog).getByLabelText('12345678 账号备注')).toHaveValue('新备注');
});

it('连接配置待重启时二维码仍可扫描并更新为已登录', async () => {
  const current = { ...account('12345678', true), connection_restart_required: true };
  const api = setupAccounts([current]);
  const read = vi.spyOn(api, 'napcatAccountLogin').mockResolvedValue({
    status: 'waiting', qr_code_url: 'https://txz.qq.com/p?pending=1',
  });
  render(<NapCatPlugin api={api} />);
  const dialog = await openLogin();
  expect(await within(dialog).findByRole('img', { name: '12345678 QQ 登录二维码' })).toBeVisible();
  read.mockResolvedValue({ status: 'online', qr_code_url: null });
  expect(await within(dialog).findByText('QQ 已登录', {}, { timeout: 4000 })).toBeVisible();
  expect(within(screen.getByRole('article', { name: 'QQ 12345678' })).getByText('已登录')).toBeVisible();
  expect(within(dialog).queryByRole('img', { name: '12345678 QQ 登录二维码' })).not.toBeInTheDocument();
});

it('手机确认后 QQ 拒绝登录时显示原因，清除已扫码提示和持续加载状态', async () => {
  const api = setupAccounts([account('12345678', true)]);
  const read = vi.spyOn(api, 'napcatAccountLogin').mockResolvedValue({ status: 'scanned', qr_code_url: null });
  render(<NapCatPlugin api={api} />);
  const dialog = await openLogin();
  expect(await within(dialog).findByText('已扫码，请在手机上确认登录')).toBeVisible();
  const message = 'QQ 登录被拒绝 (错误码 168)：账号存在安全风险，部分功能受限。请登录最新版手机 QQ，按提示恢复账号使用后再重新扫码。';
  read.mockResolvedValue({ status: 'error', qr_code_url: null, message });
  expect(await within(dialog).findByText(message, {}, { timeout: 4000 })).toBeVisible();
  expect(within(dialog).queryByText('已扫码，请在手机上确认登录')).not.toBeInTheDocument();
  expect(within(dialog).queryByRole('img', { name: 'loading' })).not.toBeInTheDocument();
  expect(within(screen.getByRole('article', { name: 'QQ 12345678' })).getByText('登录失败')).toBeVisible();
  expect(within(dialog).getByRole('button', { name: '重新扫码登录' })).toBeEnabled();
});

it('Web 新增 WS 无需填写 QQ，卡片使用后端自动识别的账号且不启动扫码', async () => {
  const api = setupAccounts([]);
  const manual = { ...account(), scan_login: false, websocket_url: 'wss://qq.example/onebot', connection_restart_required: true };
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: false, plugin_enabled: true,
    status: account().status, accounts: [], startup_revision: 'startup-one', connection_read_only: false });
  const add = vi.spyOn(api, 'addNapcatAccount').mockImplementation(async () => {
    vi.mocked(api.napcatPlugin).mockResolvedValue({ available: false, plugin_enabled: true,
      status: account().status, accounts: [manual], startup_revision: 'startup-two', connection_read_only: false });
    return manual;
  });
  const start = vi.spyOn(api, 'startNapcatAccount');
  const login = vi.spyOn(api, 'napcatAccountLogin');
  render(<NapCatPlugin api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: '新增账号' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).queryByRole('button', { name: '添加并扫码' })).not.toBeInTheDocument();
  expect(within(dialog).queryByLabelText('新增 QQ 号码')).not.toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText('新增 WebSocket 地址'), { target: { value: manual.websocket_url } });
  expect(within(dialog).getByRole('button', { name: '保存连接' })).toBeDisabled();
  const token = 'offline-external-token-at-least-32-characters';
  fireEvent.change(within(dialog).getByLabelText('新增 WebSocket 密钥'), { target: { value: token } });
  fireEvent.click(within(dialog).getByRole('button', { name: '保存连接' }));
  await waitFor(() => expect(add).toHaveBeenCalledExactlyOnceWith(undefined, '', 'startup-one', token,
    { mode: 'forward_ws', websocket_url: manual.websocket_url }));
  const card = await screen.findByRole('article', { name: 'QQ 12345678' });
  expect(within(card).getByText('待重启')).toBeVisible();
  expect(within(card).queryByRole('button', { name: /扫码/ })).not.toBeInTheDocument();
  expect(start).not.toHaveBeenCalled(); expect(login).not.toHaveBeenCalled();
  fireEvent.click(within(card).getByRole('button', { name: '编辑 QQ 12345678' }));
  expect(await screen.findByLabelText('12345678 WebSocket 密钥')).toHaveValue('');
  expect(screen.queryByRole('tab', { name: '扫码登录' })).not.toBeInTheDocument();
});

it('新增 SnowLuma 账号使用外部 WS，不能启动或显示 NapCat 扫码', async () => {
  const api = setupAccounts([]);
  const manual = { ...account(), connector: 'snowluma' as const, scan_login: false,
    websocket_url: 'ws://snowluma.example:3001/', connection_restart_required: true };
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: false, plugin_enabled: true,
    status: account().status, accounts: [], startup_revision: 'startup-one', connection_read_only: false });
  const add = vi.spyOn(api, 'addNapcatAccount').mockImplementation(async () => {
    vi.mocked(api.napcatPlugin).mockResolvedValue({ available: false, plugin_enabled: true,
      status: account().status, accounts: [manual], startup_revision: 'startup-two', connection_read_only: false });
    return manual;
  });
  const start = vi.spyOn(api, 'startNapcatAccount');
  const view = render(<NapCatPlugin api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: '新增账号' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByLabelText('SnowLuma（SL）'));
  fireEvent.change(within(dialog).getByLabelText('新增 WebSocket 地址'), { target: { value: manual.websocket_url } });
  fireEvent.change(within(dialog).getByLabelText('新增 WebSocket 密钥'), {
    target: { value: 'offline-snowluma-token-at-least-32-characters' },
  });
  fireEvent.click(within(dialog).getByRole('button', { name: '保存连接' }));
  await waitFor(() => expect(add).toHaveBeenCalledExactlyOnceWith(undefined, '', 'startup-one',
    'offline-snowluma-token-at-least-32-characters', {
      connector: 'snowluma', mode: 'forward_ws', websocket_url: manual.websocket_url,
    }));
  const card = await screen.findByRole('article', { name: 'QQ 12345678' });
  expect(within(card).getByText('待重启')).toBeVisible();
  expect(within(card).queryByRole('button', { name: /扫码/ })).not.toBeInTheDocument();
  expect(start).not.toHaveBeenCalled();
  view.unmount();
});

it('自动获取 QQ 失败时保留 WS 草稿并显示错误，不自动重试', async () => {
  const api = setupAccounts([]);
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: false, plugin_enabled: true,
    status: account().status, accounts: [], startup_revision: 'startup-one', connection_read_only: false });
  const add = vi.spyOn(api, 'addNapcatAccount').mockRejectedValue(new Error('无法获取 QQ 账号，请确认 QQ 客户端已登录。'));
  render(<NapCatPlugin api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: '新增账号' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('新增 WebSocket 地址'), { target: { value: 'ws://qq.example/' } });
  fireEvent.change(within(dialog).getByLabelText('新增 WebSocket 密钥'), { target: { value: 'offline-account-token-at-least-32-characters' } });
  fireEvent.click(within(dialog).getByRole('button', { name: '保存连接' }));
  expect(await screen.findByText('无法获取 QQ 账号，请确认 QQ 客户端已登录。')).toBeVisible();
  expect(within(screen.getByRole('dialog')).getByLabelText('新增 WebSocket 地址')).toHaveValue('ws://qq.example/');
  expect(screen.queryByRole('article')).not.toBeInTheDocument();
  expect(add).toHaveBeenCalledTimes(1);
});

it('Web 编辑外部 WS 只提交修改字段，留空密钥保留且环境只读仍禁止写入', async () => {
  const manual = { ...account(), scan_login: false, websocket_url: 'ws://qq.example:3001/' };
  const api = setupAccounts([manual]);
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: false, plugin_enabled: true,
    status: account().status, accounts: [manual], startup_revision: 'startup-one', connection_read_only: false });
  const update = vi.spyOn(api, 'updateNapcatAccountProfile').mockResolvedValue(manual);
  render(<NapCatPlugin api={api} />);
  fireEvent.click(await screen.findByRole('button', { name: '编辑 QQ 12345678' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('12345678 WebSocket 地址'), { target: { value: 'wss://qq.example/ws' } });
  fireEvent.click(within(dialog).getByRole('button', { name: '保存配置' }));
  await waitFor(() => expect(update).toHaveBeenCalledExactlyOnceWith('12345678', { websocket_url: 'wss://qq.example/ws' }, 'startup-one'));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  vi.mocked(api.napcatPlugin).mockResolvedValue({ available: false, plugin_enabled: true,
    status: account().status, accounts: [manual], startup_revision: 'startup-two', connection_read_only: true });
  await waitFor(() => expect(screen.getByRole('button', { name: '新增账号' })).toBeDisabled(), { timeout: 4000 });
  expect(screen.getByRole('button', { name: '删除 QQ 12345678' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '编辑 QQ 12345678' }));
  expect(await screen.findByLabelText('12345678 WebSocket 密钥')).toBeDisabled();
});
