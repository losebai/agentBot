import { CheckCircleFilled, DeleteOutlined, EditOutlined, ExportOutlined, PlusOutlined, QqOutlined, QrcodeOutlined, ReloadOutlined } from '@ant-design/icons';
import { Alert, Button, Input, Modal, QRCode, Radio, Space, Spin, Tabs, Tag, Tooltip } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { ApiClient, errorMessage } from '../api';
import type { NapCatAccount, NapCatLogin, NapCatProfilePatch } from '../types';
import { napcatErrors } from './NapCatStatus';

type PluginState = Awaited<ReturnType<ApiClient['napcatPlugin']>>;
type Connector = 'napcat' | 'snowluma';
const connectorLabels: Record<Connector, string> = { napcat: 'NapCat', snowluma: 'SnowLuma' };
const labels = { not_started: '未启动', starting: '启动中', running: '运行中',
  stopped: '已停止', failed: '启动失败', plugin_disabled: 'QQ 插件未启用' };
const loginLabels = { generating: '正在生成二维码', waiting: '使用手机 QQ 扫码登录',
  scanned: '已扫码，请在手机上确认登录', connecting: '手机已确认，正在初始化 QQ 连接', online: 'QQ 已登录',
  error: 'QQ 登录失败，请处理手机 QQ 的提示后重新扫码' };

/** QQ 插件同时兼容旧单实例响应和新版多 QQ 账号清单。 */
export function NapCatPlugin({ api }: { api: ApiClient }) {
  const [state, setState] = useState<PluginState>();
  const [login, setLogin] = useState<NapCatLogin>();
  const [error, setError] = useState('');
  const [action, setAction] = useState('');
  const [revision, setRevision] = useState(0);
  const active = useRef(false);
  const working = useRef(false);
  const reading = useRef<AbortController | null>(null);
  const generation = useRef(0);
  const loginFailed = useRef(false);
  const port = useRef<number | null | undefined>(null);

  useEffect(() => {
    active.current = true;
    const currentGeneration = ++generation.current;
    working.current = false;
    loginFailed.current = false;
    setAction(''); setLogin(undefined);
    let timer: ReturnType<typeof setTimeout>;
    /** 串行读取当前实例；失败后等待用户重试，避免后台认证限流。 */
    async function refresh() {
      if (!working.current) {
        const controller = new AbortController();
        reading.current = controller;
        const valid = () => active.current && generation.current === currentGeneration && !controller.signal.aborted;
        let received = false;
        try {
          const value = await api.napcatPlugin(controller.signal);
          if (valid()) {
            received = true;
            setState(value);
            // 新版返回账号清单时由多账号面板逐个读取二维码；旧版响应继续沿用单实例流程。
            // null 与缺少字段都表示旧版单实例响应，必须继续读取原扫码接口。
            if (!Array.isArray(value.accounts)) {
              if (port.current !== value.webui_port || !value.status.webui_ready) {
                port.current = value.webui_port;
                loginFailed.current = false;
                setLogin(undefined); setError('');
              }
              if (value.available && value.plugin_enabled && value.status.webui_ready && !loginFailed.current) {
                const result = await api.napcatLogin(controller.signal);
                if (valid()) { setLogin(result); setError(''); }
              }
            }
          }
        } catch (failure) {
          if (valid()) {
            loginFailed.current = true;
            if (!received) setState(undefined);
            setLogin(undefined); setError(errorMessage(failure));
          }
        }
      }
      if (active.current && generation.current === currentGeneration) timer = setTimeout(() => void refresh(), 2000);
    }
    void refresh();
    return () => { active.current = false; ++generation.current; clearTimeout(timer); reading.current?.abort(); };
  }, [api, revision]);

  /** 操作先取消读取；卸载或重启后不再显示旧二维码和旧端口的结果。 */
  async function operate(kind: 'start' | 'refresh' | 'admin') {
    if (working.current) return;
    working.current = true;
    const currentGeneration = generation.current;
    reading.current?.abort();
    const controller = new AbortController();
    reading.current = controller;
    setAction(kind); setError('');
    if (kind !== 'admin') setLogin(undefined);
    const valid = () => active.current && generation.current === currentGeneration && !controller.signal.aborted;
    try {
      if (kind === 'start') {
        await api.startNapcat();
        const value = await api.napcatPlugin(controller.signal);
        if (valid()) { setState(value); loginFailed.current = false; }
      } else if (kind === 'refresh') {
        const value = await api.refreshNapcatLogin(controller.signal);
        if (valid()) { setLogin(value); loginFailed.current = false; }
      } else await api.openNapcatAdmin();
    } catch (failure) {
      if (valid()) {
        setError(errorMessage(failure));
        if (kind !== 'admin') loginFailed.current = true;
      }
    } finally {
      if (valid()) { working.current = false; setAction(''); }
    }
  }

  const enabled = Boolean(state?.available && state?.plugin_enabled);
  const ready = enabled && Boolean(state?.status.webui_ready);
  const running = state?.status.state === 'starting' || state?.status.state === 'running';
  // 旧版接口可能省略或返回 null；只有数组才切换到多账号面板，保留单实例管理流程。
  if (Array.isArray(state?.accounts)) {
    return <section className="napcat-access napcat-multi-access" aria-label="QQ 连接器接入">
      {error && <Alert type="error" showIcon message={error} />}
      <MultiNapCatAccounts api={api} accounts={state.accounts} enabled={state.plugin_enabled} scanAvailable={state.available}
        startupRevision={state.startup_revision} tokenReadOnly={(state.connection_read_only ?? state.websocket_token_read_only) !== false}
        onRefresh={() => setRevision(value => value + 1)} />
    </section>;
  }
  return <section className="setting-row napcat-access" aria-label="QQ NapCat 接入">
    <div className="setting-description">
      <div className="napcat-heading"><h3>NapCat 接入</h3>
        {state?.status && <Tag color={ready ? 'green' : undefined}>{labels[state.status.state]}</Tag>}
      </div>
      {!state && !error && <Spin size="small" />}
      {state && !state.available && <p>请在 Windows 桌面版中启动 NapCat。</p>}
      {state?.available && !state.plugin_enabled && <p>请先启用 QQ 插件并重启后端。</p>}
      {state?.available && <>
        <p>启动后直接扫码，完成手机确认即可接入。</p>
        <p className="napcat-port">管理端口 <code>{ready && state.webui_port ? state.webui_port : '未监听'}</code></p>
      </>}
      <Space wrap className="napcat-actions">
        <Button type="primary" disabled={!enabled || running || Boolean(action)} loading={action === 'start'}
          onClick={() => void operate('start')}>启动 NapCat</Button>
        <Button icon={<ExportOutlined aria-hidden />} disabled={!ready || Boolean(action)} loading={action === 'admin'}
          onClick={() => void operate('admin')}>打开后台管理界面</Button>
      </Space>
      {state?.status.error_code && <Alert type="error" showIcon message={
        napcatErrors[state.status.error_code] || 'NapCat 启动未完成，请检查运行环境。'
      } />}
      {error && <Alert type="error" showIcon message={error} />}
    </div>
    {state?.available && <div className="napcat-login" aria-label="QQ 扫码登录">
      <div className="napcat-qr">
        {login?.status === 'online' ? <CheckCircleFilled className="napcat-online" />
          : login?.qr_code_url ? <div role="img" aria-label="QQ 登录二维码">
            <QRCode value={login.qr_code_url} type="svg" size={184} bordered={false} />
          </div> : ready && !error && login?.status !== 'error' ? <Spin /> : <QrcodeOutlined className="napcat-placeholder" />}
      </div>
      <strong>{login ? (login.message || loginLabels[login.status]) : ready ? '等待登录二维码' : '启动后显示二维码'}</strong>
      {login?.status !== 'online' && <Button type="text" icon={<ReloadOutlined aria-hidden />} disabled={!ready || Boolean(action)}
        loading={action === 'refresh'} onClick={() => void operate('refresh')}>刷新二维码</Button>}
    </div>}
  </section>;
}

/** Web 可登记外部正向 WS；桌面另提供由后端分配连接的扫码入口。 */
function MultiNapCatAccounts({ api, accounts, enabled, scanAvailable, startupRevision, tokenReadOnly, onRefresh }: {
  api: ApiClient; accounts: NapCatAccount[]; enabled: boolean; scanAvailable: boolean; onRefresh: () => void;
  startupRevision?: string | null; tokenReadOnly: boolean;
}) {
  const [accountId, setAccountId] = useState('');
  const [accountName, setAccountName] = useState('');
  const [connector, setConnector] = useState<Connector>('napcat');
  const [mode, setMode] = useState<'scan' | 'forward_ws'>(scanAvailable ? 'scan' : 'forward_ws');
  const [address, setAddress] = useState('');
  const [secret, setSecret] = useState('');
  const [showAdd, setShowAdd] = useState(false);
  const [newLoginAccount, setNewLoginAccount] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const active = useRef(true);
  const canEdit = enabled && !tokenReadOnly && Boolean(startupRevision);
  const napcat = connector === 'napcat';
  const validAccount = mode === 'scan' ? scanAvailable && /^[1-9][0-9]{4,19}$/.test(accountId.trim())
    : /^wss?:\/\/[^\s]+$/i.test(address.trim()) && secret.length >= 32;

  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);

  /** 保存期间锁住弹窗；关闭后不保留上一次账号草稿。 */
  function closeAdd() {
    if (saving) return;
    setShowAdd(false); setAccountId(''); setAccountName(''); setError('');
    setConnector('napcat');
    setMode(scanAvailable ? 'scan' : 'forward_ws'); setAddress(''); setSecret('');
  }

  /** WS 只提交连接信息，由后端读取真实 QQ；只有扫码账号新增后打开登录弹窗。 */
  async function addAccount() {
    if (saving || !canEdit || !validAccount) return;
    setSaving(true); setError('');
    try {
      if (mode === 'forward_ws') {
        const connection = { mode: 'forward_ws' as const, websocket_url: address.trim(),
          ...(connector === 'snowluma' ? { connector } : {}) };
        await api.addNapcatAccount(undefined, accountName.trim(), startupRevision!, secret,
          connection);
      } else await api.addNapcatAccount(accountId.trim(), accountName.trim() || accountId.trim(), startupRevision!);
      if (active.current) {
        setNewLoginAccount(mode === 'scan' ? accountId.trim() : ''); setShowAdd(false); setAccountId(''); setAccountName('');
        setConnector('napcat'); setMode(scanAvailable ? 'scan' : 'forward_ws'); setAddress(''); setSecret(''); onRefresh();
      }
    } catch (failure) { if (active.current) setError(errorMessage(failure)); }
    finally { if (active.current) setSaving(false); }
  }

  return <div className="napcat-accounts">
    <div className="napcat-account-toolbar">
      <span><strong>{accounts.length}</strong> 个 QQ 账号 <span className="napcat-toolbar-divider">·</span> 可选 NapCat / SnowLuma</span>
      <Button size="small" type="primary" icon={<PlusOutlined aria-hidden />} disabled={!canEdit}
        onClick={() => setShowAdd(true)}>新增账号</Button>
    </div>
    {!enabled && <Alert type="info" showIcon message="请先启用 QQ 插件并重启后端，再配置账号连接。" />}
    {tokenReadOnly && <Alert type="info" showIcon message="当前启动配置只读，无法新增、编辑或删除 QQ 账号。" />}
    <Modal open={showAdd} title="新增 QQ 账号" footer={null} onCancel={closeAdd} width={420}
      closable={!saving} maskClosable={!saving} keyboard={!saving}>
      <div className="napcat-account-form">
        {mode === 'scan' && <label>QQ 号码<Input aria-label="新增 QQ 号码" value={accountId} maxLength={20}
          placeholder="输入要扫码登录的 QQ 号" onChange={event => setAccountId(event.target.value)} /></label>}
        <label>账号备注（可选）<Input aria-label="新增 QQ 备注" value={accountName} maxLength={100}
          placeholder="例如：工作号" onChange={event => setAccountName(event.target.value)} /></label>
        <Radio.Group aria-label="QQ 连接器" value={connector} onChange={event => {
          const value = event.target.value as Connector;
          setConnector(value); setMode(value === 'napcat' && scanAvailable ? 'scan' : 'forward_ws');
        }} options={[{ label: 'NapCat', value: 'napcat' }, { label: 'SnowLuma（SL）', value: 'snowluma' }]} />
        {napcat && scanAvailable && <Radio.Group aria-label="账号接入方式" value={mode} onChange={event => setMode(event.target.value)}
          options={[{ label: '扫码登录', value: 'scan' }, { label: 'WS 直接连接', value: 'forward_ws' }]} />}
        {mode === 'forward_ws' ? <>
          <label>{connectorLabels[connector]} 正向 WebSocket 地址<Input aria-label="新增 WebSocket 地址" value={address} maxLength={2048}
            placeholder="ws://127.0.0.1:3001/" onChange={event => setAddress(event.target.value)} /></label>
          <label>WebSocket 密钥<Input.Password aria-label="新增 WebSocket 密钥" value={secret} maxLength={4096}
            autoComplete="new-password" placeholder="至少 32 字符，与 QQ 客户端配置一致" onChange={event => setSecret(event.target.value)} /></label>
          <p>填写已登录 QQ 客户端的正向 WS/WSS 地址和密钥，保存时自动获取 QQ 号码。连接配置保存后手动重启后端生效。</p>
        </> : <p>自动创建独立的 NapCat 正向 WS 地址和密钥，添加后直接显示登录二维码。机器人接入配置需通过“服务 → 重启后端”生效。</p>}
        {error && <Alert type="error" showIcon message={error} />}
        <div className="napcat-dialog-actions"><Button onClick={closeAdd} disabled={saving}>取消</Button>
          <Button type="primary" disabled={!canEdit || !validAccount} loading={saving}
            onClick={() => void addAccount()}>{mode === 'scan' ? '添加并扫码' : '保存连接'}</Button></div>
      </div>
    </Modal>
    {!accounts.length && <div className="napcat-account-empty"><QqOutlined aria-hidden />
      <strong>添加第一个 QQ 账号</strong><span>每个账号使用独立的连接地址和密钥。</span></div>}
    <div className="napcat-account-grid">
      {accounts.map(account => <AccountScanLogin key={account.account_id} api={api}
        account={account} enabled={enabled} scanAvailable={scanAvailable} onRefresh={onRefresh} initialLogin={newLoginAccount === account.account_id}
        canEdit={canEdit} startupRevision={startupRevision} />)}
    </div>
  </div>;
}

/** 账号轮询与卡片绑定；二维码和配置只在当前账号弹窗中展示。 */
function AccountScanLogin({ api, account, enabled, scanAvailable, onRefresh, canEdit, startupRevision, initialLogin = false }: {
  api: ApiClient; account: NapCatAccount; enabled: boolean; scanAvailable: boolean; onRefresh: () => void;
  canEdit: boolean; startupRevision?: string | null; initialLogin?: boolean;
}) {
  const [login, setLogin] = useState<NapCatLogin>();
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState('');
  const [revision, setRevision] = useState(0);
  const [tab, setTab] = useState('config');
  const [open, setOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [name, setName] = useState('');
  const [connector, setConnector] = useState<Connector>('napcat');
  const [address, setAddress] = useState('');
  const [token, setToken] = useState('');
  const refreshRequested = useRef(false);
  const autoOpened = useRef(false);
  const active = useRef(false);
  const working = useRef(false);
  const reading = useRef<AbortController>();
  const activeConnector: Connector = account.connector ?? 'napcat';
  const pending = Boolean(account.connection_restart_required || account.websocket_token_restart_required);
  const supportsScan = activeConnector === 'napcat'
    && Boolean(account.scan_login && account.connection_mode === 'forward_ws');
  const manual = activeConnector === 'snowluma'
    || (account.connection_mode === 'forward_ws' && !account.scan_login);
  const ready = enabled && scanAvailable && supportsScan && account.status.webui_ready;
  const running = account.status.state === 'starting' || account.status.state === 'running';
  const accountId = account.account_id;

  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);

  useEffect(() => {
    const controller = new AbortController();
    reading.current = controller;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refreshCode = refreshRequested.current;
    refreshRequested.current = false;
    setLogin(undefined);
    if (!ready || working.current) return () => controller.abort();

    /** 每号串行轮询，关闭服务或换码立即取消，失败后等待显式重试。 */
    async function readLogin(refresh = false) {
      if (refresh) setBusy('refresh');
      try {
        const value = refresh
          ? await api.refreshNapcatAccountLogin(accountId, controller.signal)
          : await api.napcatAccountLogin(accountId, controller.signal);
        if (controller.signal.aborted) return;
        setLogin(value); setError('');
        timer = setTimeout(() => void readLogin(), 2000);
      } catch (failure) {
        if (!controller.signal.aborted) { setLogin(undefined); setError(errorMessage(failure)); }
      } finally {
        if (!controller.signal.aborted) setBusy('');
      }
    }
    void readLogin(refreshCode);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, accountId, account.port, ready, revision]);

  /** 图标与编辑按钮共用入口，草稿只在打开弹窗时取当前账号的公开配置。 */
  function showDialog(nextTab: 'config' | 'login') {
    setName(account.name); setConnector(activeConnector); setAddress(account.websocket_url || ''); setToken('');
    setTab(nextTab); setOpen(true);
  }

  /** 点击扫码即启动本号，正在启动或已就绪时直接显示当前登录状态。 */
  function showLogin() {
    showDialog('login');
    if (enabled && supportsScan && !ready && !running) void operate(offline ? 'relogin' : 'start');
  }

  useEffect(() => {
    // 新增后只自动打开一次；后续轮询不能重新弹窗或重复启动实例。
    if (initialLogin && !autoOpened.current) { autoOpened.current = true; showLogin(); }
  }, [initialLogin]);

  /** 账号操作期间取消旧读取，避免旧在线状态和二维码覆盖操作结果。 */
  async function operate(kind: 'start' | 'relogin' | 'save' | 'delete') {
    if (working.current) return;
    working.current = true; reading.current?.abort(); setBusy(kind); setActionError('');
    if (kind === 'start' || kind === 'relogin') setLogin(undefined);
    try {
      if (kind === 'delete') {
        await api.deleteNapcatAccount(accountId, startupRevision!);
      } else if (kind === 'save') {
        const changes: NapCatProfilePatch = {};
        if (name.trim() !== account.name) changes.name = name.trim();
        if (connector !== activeConnector) changes.connector = connector;
        if (address.trim() !== account.websocket_url) changes.websocket_url = address.trim();
        if (token) changes.websocket_token = token;
        await api.updateNapcatAccountProfile(accountId, changes, startupRevision!);
      } else if (!supportsScan) {
        await api.prepareNapcatAccountScan(accountId, startupRevision!);
        await api.startNapcatAccount(accountId);
      } else if (kind === 'relogin') {
        await api.reloginNapcatAccount(accountId);
      } else await api.startNapcatAccount(accountId);
      if (active.current) {
        if (kind === 'save') { setOpen(false); setToken(''); }
        if (kind === 'delete') { setConfirmDelete(false); setOpen(false); }
        onRefresh();
      }
    } catch (failure) { if (active.current) { setActionError(errorMessage(failure)); onRefresh(); } }
    finally {
      working.current = false;
      if (active.current) { setBusy(''); setRevision(value => value + 1); }
    }
  }

  /** 换码只影响本账号，旧请求在新一轮副作用建立前就已取消。 */
  function refreshLogin() {
    reading.current?.abort(); refreshRequested.current = true; setError('');
    setRevision(value => value + 1);
  }

  const online = ready && login?.status === 'online';
  const offline = account.status.state === 'stopped' || account.status.state === 'failed'
    || (ready && Boolean(login && login.status !== 'online'));
  const statusText = manual ? (pending ? '待重启' : '已配置') : online ? '已登录' : login?.status === 'error' ? '登录失败' : !supportsScan ? '待配置'
    : offline ? '待扫码登录' : running ? '连接中' : '未登录';
  const unavailable = manual ? (pending ? `${connectorLabels[activeConnector]} 连接配置已保存，请手动重启后端生效。` : '')
    : pending ? (scanAvailable ? '可直接扫码登录。机器人接入配置已保存，使用“服务 → 重启后端”生效。' : '连接配置已保存，请手动重启后端生效。')
    : !supportsScan ? '点击“准备扫码登录”，将此账号切换为独立的 NapCat 正向 WS。' : '';
  const hint = login ? (login.message || loginLabels[login.status]) : !enabled ? '请在桌面版启用 QQ 插件'
    : !supportsScan ? '完成账号准备后显示二维码'
    : error || account.status.error_code ? '二维码暂不可用，请处理错误后重试'
    : account.status.state === 'starting' ? '正在准备二维码'
    : ready ? '正在读取登录状态' : '点击“扫码登录”生成二维码';
  const scanLabel = !supportsScan ? '准备扫码登录' : offline ? '重新扫码登录' : '扫码登录';
  const hasChanges = connector !== activeConnector || name.trim() !== account.name
    || address.trim() !== (account.websocket_url || '') || Boolean(token);
  const failure = actionError || error || (account.status.error_code && (napcatErrors[account.status.error_code] || account.status.error_code));

  return <>
    <article className={`napcat-account-card${online ? ' is-online' : ''}`} aria-label={`QQ ${accountId}`}>
      <div className="napcat-account-top"><Tag color={online ? 'green' : login?.status === 'error' ? 'red' : pending ? 'gold' : undefined}>{statusText}</Tag>
        <Tooltip title="删除账号"><Button type="text" size="small" danger icon={<DeleteOutlined aria-hidden />}
          aria-label={`删除 QQ ${accountId}`} disabled={!canEdit || Boolean(busy)} onClick={() => setConfirmDelete(true)} /></Tooltip></div>
      <button className="napcat-account-avatar" aria-label={`编辑 QQ ${accountId}`} onClick={() => showDialog('config')}>
        <QqOutlined aria-hidden /><span className="napcat-avatar-edit"><EditOutlined aria-hidden /></span>
      </button>
      <div className="napcat-account-identity"><strong title={account.name}>{account.name}</strong><span>{accountId}</span></div>
      <div className="napcat-account-footer">{scanAvailable && !manual && <Button size="small" type="text" icon={<QrcodeOutlined aria-hidden />}
        disabled={!enabled || Boolean(busy)} onClick={showLogin}>
        {online ? '登录状态' : scanLabel}</Button>}
        <Button type="text" size="small" icon={<EditOutlined aria-hidden />} aria-label={`编辑配置 ${accountId}`}
          onClick={() => showDialog('config')}>编辑</Button></div>
      {failure && <Tooltip title={failure}><span className="napcat-card-error">{failure}</span></Tooltip>}
    </article>
    <Modal open={open} title={<span className="napcat-modal-title"><QqOutlined /> {account.name} <small>QQ {accountId}</small></span>}
      footer={null} width={460} onCancel={() => { if (!busy) { setOpen(false); setToken(''); } }}
      closable={!busy} maskClosable={!busy} keyboard={!busy}>
      {unavailable && <Alert type="info" showIcon message={unavailable} />}
      {failure && <Alert type="error" showIcon message={failure} />}
      <Tabs activeKey={tab} onChange={setTab} items={[
        { key: 'config', label: '账号配置', children: <div className="napcat-account-form">
          <div className="napcat-connection-badge"><span className="napcat-connection-dot" />{connectorLabels[connector]} 正向 WebSocket</div>
          <Radio.Group aria-label={`${accountId} QQ 连接器`} value={connector} disabled={!canEdit || Boolean(busy)} onChange={event => {
            const value = event.target.value as Connector;
            setConnector(value);
            if (value !== activeConnector) { setAddress(''); setToken(''); }
            if (value === 'snowluma') setLogin(undefined);
          }} options={[{ label: 'NapCat', value: 'napcat' }, { label: 'SnowLuma（SL）', value: 'snowluma' }]} />
          {!supportsScan && !manual ? <Button type="primary" disabled={!scanAvailable || !canEdit || pending} loading={busy === 'start'}
            onClick={() => void operate('start')}>准备扫码登录</Button> : <>
            <label>账号备注<Input aria-label={`${accountId} 账号备注`} value={name} maxLength={100} disabled={!canEdit || Boolean(busy)}
              onChange={event => setName(event.target.value)} /></label>
            <label>{connectorLabels[connector]} WebSocket 地址<Input aria-label={`${accountId} WebSocket 地址`} value={address} disabled={!canEdit || Boolean(busy)}
              onChange={event => setAddress(event.target.value)} /></label>
            <label>OneBot WebSocket 密钥<Input.Password aria-label={`${accountId} WebSocket 密钥`} value={token}
              placeholder={account.websocket_token_is_set ? '已设置，留空保留' : '输入至少 32 字符的独立密钥'} autoComplete="new-password"
              disabled={!canEdit || Boolean(busy)} onChange={event => setToken(event.target.value)} /></label>
            <p>地址和密钥仅属于此 QQ。连接配置保存后，手动重启后端生效。</p>
            <div className="napcat-dialog-actions"><Button danger icon={<DeleteOutlined aria-hidden />} disabled={!canEdit || Boolean(busy)}
              onClick={() => setConfirmDelete(true)}>删除账号</Button>
              <Button type="primary" disabled={!canEdit || !hasChanges || !name.trim() || !address.trim()
                || Boolean((connector !== activeConnector && token.length < 32) || (connector === activeConnector && token && token.length < 32))}
                loading={busy === 'save'} onClick={() => void operate('save')}>保存配置</Button></div>
          </>}
        </div> },
        ...(scanAvailable && !manual ? [{ key: 'login', label: '扫码登录', children: <div className="napcat-account-login" role="region" aria-label={`${accountId} QQ 扫码登录`}>
          <div className="napcat-qr">
            {online ? <CheckCircleFilled className="napcat-online" />
              : ready && login?.qr_code_url ? <div role="img" aria-label={`${accountId} QQ 登录二维码`}>
                <QRCode value={login.qr_code_url} type="svg" size={184} bordered={false} /></div>
              : (ready && !error && login?.status !== 'error') || account.status.state === 'starting' ? <Spin />
              : <QrcodeOutlined className="napcat-placeholder" />}
          </div><strong>{hint}</strong>
          <Space wrap>
            {!ready && <Button type="primary" icon={<QrcodeOutlined aria-hidden />}
              disabled={!enabled || (supportsScan && running) || (supportsScan ? account.websocket_token_is_set === false : !canEdit) || Boolean(busy)}
              loading={busy === 'start' || busy === 'relogin' || account.status.state === 'starting'}
              onClick={() => void operate(offline ? 'relogin' : 'start')}>{scanLabel}</Button>}
            {ready && !online && <Button icon={<ReloadOutlined aria-hidden />} disabled={Boolean(busy)}
              loading={busy === 'refresh'} onClick={refreshLogin}>刷新二维码</Button>}
            {ready && <Button type="text" disabled={Boolean(busy)} loading={busy === 'relogin'}
              onClick={() => void operate('relogin')}>重新扫码登录</Button>}
          </Space>
          <p>请使用 QQ {accountId} 扫码，并在手机上确认登录。</p>
        </div> }] : []),
      ]} />
    </Modal>
    <Modal open={confirmDelete} title={`删除 QQ ${accountId}？`} width={400}
      okText="确认删除" cancelText="取消" okButtonProps={{ danger: true, loading: busy === 'delete' }}
      cancelButtonProps={{ disabled: Boolean(busy) }} closable={!busy} maskClosable={!busy} keyboard={!busy}
      onCancel={() => { if (!busy) setConfirmDelete(false); }} onOk={() => void operate('delete')}>
      <p>{manual ? '将移除此 QQ 的账号及连接配置，聊天记录和本地资料保留。'
        : '将停止此 QQ 的托管实例并移除账号及连接配置。聊天记录和本地资料保留；重新添加后需要扫码登录。'}</p>
      <p>删除后请手动重启后端使连接配置生效。</p>
      {actionError && <Alert type="error" showIcon message={actionError} />}
    </Modal>
  </>;
}
