import { Alert, Button, ConfigProvider, Drawer, Input, Spin } from 'antd';
import { DashboardOutlined, LogoutOutlined, MenuOutlined, MessageOutlined, SettingOutlined, ApiOutlined, RobotOutlined, HistoryOutlined, TagsOutlined } from '@ant-design/icons';
import { useCallback, useEffect, useState } from 'react';
import { ApiClient, errorMessage } from './api';
import { Overview } from './pages/Overview';
import { Settings } from './pages/Settings';
import { Chat } from './pages/Chat';
import { Providers } from './pages/Providers';
import { Sessions } from './pages/Sessions';
import { AgentManagement } from './pages/AgentManagement';
import { AgentMenu } from './components/AgentMenu';
import { McpServers } from './pages/McpServers';
import { Plugins } from './pages/Plugins';
import { PluginConfiguration } from './pages/PluginConfiguration';
import { PluginMenu } from './components/PluginMenu';
import { hasPluginConfiguration, useRunningPlugins } from './plugin-runtime';
import { MemoryCenter } from './components/MemoryCenter';
import { AutomaticTasks } from './pages/AutomaticTasks';
import { Autonomy } from './pages/Autonomy';

// 组件库与页面共享白粉蓝主题，统一控件尺寸、可读性和状态反馈。
const workspaceTheme = {
  token: {
    colorPrimary: '#6975d3', colorInfo: '#2563eb', colorSuccess: '#24836b',
    colorWarning: '#9b702f', colorError: '#b94b4b',
    colorSuccessBg: '#f5f8f5', colorSuccessBorder: '#dce7de',
    colorWarningBg: '#fcf9f1', colorWarningBorder: '#ece1c8',
    colorErrorBg: '#fcf5f5', colorErrorBorder: '#eddcdc',
    colorInfoBg: '#eff6ff', colorInfoBorder: '#cddffc',
    colorText: '#1e293b', colorTextSecondary: '#64748b',
    colorBorder: '#d8e1ed', colorBgLayout: '#f3f6fb',
    borderRadius: 8, fontSize: 14, controlHeight: 38,
    fontFamily: 'Inter, Segoe UI, Microsoft YaHei, sans-serif',
  },
  components: {
    Button: { primaryShadow: 'none', defaultShadow: 'none', dangerShadow: 'none' },
    Tabs: { inkBarColor: '#8c78cf', itemSelectedColor: '#6975d3', itemHoverColor: '#9e65b0' },
    Select: { optionSelectedBg: '#eef0ff', optionActiveBg: '#f7f3fc' },
    Modal: { borderRadiusLG: 14 },
  },
};

const titles: Record<string, string> = {overview:'运行概览', settings:'机器人配置',
  'plugin-center':'插件中心', 'plugin-qqbot':'QQ 配置', 'plugin-bilibili':'B站配置', 'plugin-comfy':'Comfy 配置',
  'plugin-stickers':'表情包配置', 'plugin-gpt_sovits':'GPT-SoVITS 配置',
  chat:'对话测试', providers:'供应商与模型', sessions:'会话记录', agents:'角色配置',
  autonomy: '持续智能体', 'automatic-tasks': '自动任务',
  'remote-services':'远程服务', memory:'记忆中心'};

const mobilePrimaryItems = [
  { key: 'overview', label: '概览', icon: <DashboardOutlined aria-hidden /> },
  { key: 'chat', label: '对话', icon: <MessageOutlined aria-hidden /> },
  { key: 'agents', label: '角色', icon: <RobotOutlined aria-hidden /> },
  { key: 'plugin-center', label: '插件', icon: <ApiOutlined aria-hidden /> },
];

const mobileMoreItems = [
  { key: 'settings', label: '机器人配置', icon: <SettingOutlined aria-hidden /> },
  { key: 'providers', label: '供应商与模型', icon: <ApiOutlined aria-hidden /> },
  { key: 'memory', label: '记忆中心', icon: <TagsOutlined aria-hidden /> },
  { key: 'sessions', label: '会话记录', icon: <HistoryOutlined aria-hidden /> },
  { key: 'remote-services', label: '远程服务', icon: <ApiOutlined aria-hidden /> },
];

const mobileAgentItems = [
  { key: 'autonomy', label: '持续智能体', icon: <RobotOutlined aria-hidden /> },
  { key: 'automatic-tasks', label: '自动任务', icon: <HistoryOutlined aria-hidden /> },
];

const mobilePluginItems = [
  { key: 'plugin-qqbot', label: 'QQ 配置', icon: <ApiOutlined aria-hidden /> },
  { key: 'plugin-bilibili', label: 'B站配置', icon: <ApiOutlined aria-hidden /> },
  { key: 'plugin-comfy', label: 'Comfy 配置', icon: <ApiOutlined aria-hidden /> },
  { key: 'plugin-stickers', label: '表情包配置', icon: <ApiOutlined aria-hidden /> },
  { key: 'plugin-gpt_sovits', label: 'GPT-SoVITS 配置', icon: <ApiOutlined aria-hidden /> },
];

/** 插件子菜单按运行状态展示，避免未启用时进入无效配置页。 */
function MobilePluginItems({ token, page, onSelect }: {
  token: string; page: string; onSelect: (page: string) => void;
}) {
  const { runningPlugins, pluginsLoading, pluginsError } = useRunningPlugins(token, page);
  return <>
    {mobilePluginItems.filter(item => runningPlugins.has(item.key.replace('plugin-', ''))).map(item =>
      <button type="button" key={item.key} aria-label={item.label} className={page === item.key ? 'active' : ''}
        aria-current={page === item.key ? 'page' : undefined} onClick={() => onSelect(item.key)}>
        {item.icon}<span>{item.label}</span>
      </button>)}
    {!pluginsLoading && !runningPlugins.size && !pluginsError
      && <span className="mobile-submenu-empty">暂无运行中的插件配置</span>}
    {pluginsError && <span role="alert" className="plugin-menu-error">插件状态读取失败，请刷新页面</span>}
  </>;
}

/** 手机端底部只保留一级入口，二级菜单从左侧抽屉展开，避免把所有页面挤在底栏。 */
function MobileBottomNav({ token, page, canLogout, onNavigate, onLogout }: {
  token: string; page: string; canLogout: boolean; onNavigate: (page: string) => void; onLogout: () => void;
}) {
  const [drawerMode, setDrawerMode] = useState<'agents' | 'plugins' | 'more' | null>(null);
  const active = (key: string) => key === 'plugin-center' ? page.startsWith('plugin')
    : key === 'agents' ? page === 'agents' || mobileAgentItems.some(item => item.key === page) : page === key;
  const drawerItems = drawerMode === 'agents' ? mobileAgentItems : mobileMoreItems;
  const drawerTitle = drawerMode === 'agents' ? '角色和人格'
    : drawerMode === 'plugins' ? '插件管理' : '更多功能';
  function select(next: string) { onNavigate(next); setDrawerMode(null); }
  function selectPrimary(next: string) {
    if (next === 'agents') { onNavigate(next); setDrawerMode('agents'); return; }
    if (next === 'plugin-center') { onNavigate(next); setDrawerMode('plugins'); return; }
    select(next);
  }
  return <>
    <div className="mobile-bottom-nav">
      {mobilePrimaryItems.map(item => <button type="button" key={item.key}
        className={active(item.key) ? 'active' : ''} aria-current={active(item.key) ? 'page' : undefined}
        onClick={() => selectPrimary(item.key)}>{item.icon}<span>{item.label}</span></button>)}
      <button type="button" aria-label="更多" className={drawerMode === 'more' || mobileMoreItems.some(item => item.key === page) ? 'active' : ''}
        aria-expanded={drawerMode === 'more'}
        onClick={() => setDrawerMode(value => value === 'more' ? null : 'more')}><MenuOutlined aria-hidden /><span>更多</span></button>
    </div>
    <Drawer className="mobile-secondary-drawer" title={drawerTitle} placement="left" width={248}
      open={drawerMode !== null} onClose={() => setDrawerMode(null)} destroyOnClose>
      <div className="mobile-secondary-menu">
        {drawerMode === 'plugins' ? <MobilePluginItems token={token} page={page} onSelect={select} />
          : drawerItems.map(item => <button type="button" key={item.key} aria-label={item.label}
            className={page === item.key ? 'active' : ''} aria-current={page === item.key ? 'page' : undefined}
            onClick={() => select(item.key)}>{item.icon}<span>{item.label}</span></button>)}
      </div>
      {canLogout && <Button className="mobile-more-logout" icon={<LogoutOutlined />} onClick={onLogout}>退出管理</Button>}
    </Drawer>
  </>;
}

/** 按服务端登录模式进入工作台；插件设置保留草稿，离开配置页取消专属读取。 */
export function App() {
  // 工作台客户端由浏览器附带会话 Cookie，不持有 Bearer 凭据。
  const token = '';
  // null 表示尚未登录，0 表示服务端免登录，其余为本次会话的到期时间。
  const [session, setSession] = useState<number | null>(null);
  const [access, setAccess] = useState<'loading' | 'ready' | 'failed'>('loading');
  const [candidate, setCandidate] = useState('');
  const [error, setError] = useState('');
  const [connecting, setConnecting] = useState(false);
  const [page, setPage] = useState('overview');
  const [visited, setVisited] = useState(['overview']);
  const canLogout = Boolean(session);
  /** 退出或过期时丢弃已访问页面和未提交草稿。 */
  const closeWorkspace = useCallback(() => {
    setSession(null); setVisited(['overview']); setPage('overview');
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    /** 先由后端确认是否免登录或已有有效会话，查询失败不能自动放行。 */
    async function checkAccess() {
      try {
        const mode = await new ApiClient('').auth(controller.signal);
        if (controller.signal.aborted) return;
        if (mode.password_required === false) setSession(0);
        else if (mode.session_expires_in) setSession(Date.now() + mode.session_expires_in * 1000);
        setAccess('ready');
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(errorMessage(failure));
        setAccess('failed');
      }
    }
    void checkAccess();
    // 卸载或 StrictMode 重建时取消旧查询，防止旧响应改变入口状态。
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!session) return;
    const timeout = window.setTimeout(() => {
      closeWorkspace(); setError('登录已过期，请重新登录。');
    }, session - Date.now());
    return () => window.clearTimeout(timeout);
  }, [session, closeWorkspace]);
  /** 密码验证后再确认浏览器接受了 Cookie，不在页面中保留密码。 */
  async function connect() {
    if (!candidate.trim() || connecting) return;
    setConnecting(true); setError('');
    try {
      const client = new ApiClient(token);
      await client.login(candidate);
      setCandidate('');
      const mode = await client.auth();
      if (!mode.session_expires_in) throw new Error('未能建立登录会话，请确认浏览器允许 Cookie。');
      setSession(Date.now() + mode.session_expires_in * 1000);
    } catch (failure) { setError(errorMessage(failure)); }
    finally { setConnecting(false); }
  }
  /** 一级导航按需挂载页面，已访问的配置保留当前草稿。 */
  function navigate(next: string) { setPage(next); setVisited(previous => [...new Set([...previous, next])]); }
  /** 只有后端确认清除 Cookie 后才退出，避免刷新时意外恢复。 */
  async function logout() {
    if (connecting) return;
    setConnecting(true); setError('');
    try { await new ApiClient(token).logout(); closeWorkspace(); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setConnecting(false); }
  }
  return <ConfigProvider theme={workspaceTheme}>
    {access !== 'ready' ? <main className="page-content">{access === 'loading' ? <Spin tip="正在连接管理服务"><div className="loading" /></Spin> : <Alert message={error} type="error" showIcon />}</main>
      : session === null ? <main className="login-screen">
      <form className="login-form" onSubmit={event => { event.preventDefault(); void connect(); }}>
        <div className="brand-lockup"><span className="bot-mark">TB</span><span>taobot</span></div>
        <h1>登录工作台</h1><p>输入管理员密码，管理你的机器人。</p>
        {error && <Alert message={error} type="error" showIcon className="notice" />}
        <label htmlFor="admin-password">管理员密码</label>
        <Input.Password id="admin-password" value={candidate} autoComplete="off" size="large" placeholder="输入管理员密码" onChange={event => setCandidate(event.target.value)} />
        <Button block type="primary" size="large" htmlType="submit" loading={connecting} disabled={!candidate.trim()}>登录</Button>
        <span className="login-note">此浏览器将保持登录 7 天，不保存密码。</span>
      </form></main>
      : <div className="workspace"><aside className="sidebar"><div className="brand-lockup"><span className="bot-mark">TB</span><span>taobot</span></div><p className="nav-label">工作空间</p><nav aria-label="主导航">{[
        { key: 'overview', label: '运行概览', icon: <DashboardOutlined /> },
        { key: 'agents', label: '角色和人格', icon: <RobotOutlined /> },
        { key: 'settings', label: '机器人配置', icon: <SettingOutlined /> },
        { key: 'providers', label: '供应商与模型', icon: <ApiOutlined /> },
        { key: 'memory', label: '记忆中心', icon: <TagsOutlined /> },
        { key: 'chat', label: '对话测试', icon: <MessageOutlined /> },
        { key: 'sessions', label: '会话记录', icon: <HistoryOutlined /> },
        { key: 'remote-services', label: '远程服务', icon: <ApiOutlined /> },
        { key: 'plugins', label: '插件管理', icon: <ApiOutlined /> },
      ].map(item => item.key === 'agents' ? <AgentMenu key={item.key} page={page} onNavigate={navigate} />
        : item.key === 'plugins' ? <PluginMenu key={item.key} token={token} page={page} onNavigate={navigate} />
        : <button key={item.key} className={page === item.key ? 'active' : ''} aria-current={page === item.key ? 'page' : undefined} onClick={() => navigate(item.key)}>{item.icon}{item.label}</button>)}</nav><div className="sidebar-footer"><span className="status-dot" />管理服务已连接{canLogout && <button onClick={logout} aria-label="退出管理"><LogoutOutlined /></button>}</div></aside>
        <MobileBottomNav token={token} page={page} canLogout={canLogout} onNavigate={navigate} onLogout={logout} />
        <main className="main-area"><header className="topbar"><span className="topbar-title">{titles[page]}</span><span className="workspace-label">taobot</span></header>
          {error && <Alert message={error} type="error" showIcon className="notice" />}
          <section hidden={page !== 'overview'}>{visited.includes('overview') && <Overview token={token} />}</section>
          {/* 单实例只编辑平台配置，常用字段和完整字段共用同一份草稿。 */}
          <section hidden={page !== 'settings'}>{visited.includes('settings') && <Settings token={token} complete
            onPlugins={() => navigate('plugin-center')}
            description="修改机器人通用配置，切换分类保留草稿。插件配置请前往各自的插件页面。" />}</section>
          <section hidden={page !== 'plugin-center'}>
            {visited.includes('plugin-center') && <Plugins token={token}
              onConfigure={id => { if (hasPluginConfiguration(id)) navigate(`plugin-${id}`); }} />}
          </section>
          {visited.includes('plugin-qqbot') && <PluginConfiguration token={token} pluginId="qqbot"
            active={page === 'plugin-qqbot'} />}
          {page === 'plugin-bilibili' && <PluginConfiguration token={token} pluginId="bilibili" />}
          {visited.includes('plugin-comfy') && <PluginConfiguration token={token} pluginId="comfy"
            active={page === 'plugin-comfy'} />}
          {/* 表情图库按当前页面启停读取，已访问的模型配置保留未保存草稿。 */}
          {visited.includes('plugin-stickers') && <PluginConfiguration token={token} pluginId="stickers"
            active={page === 'plugin-stickers'} />}
          {visited.includes('plugin-gpt_sovits') && <PluginConfiguration token={token} pluginId="gpt_sovits"
            active={page === 'plugin-gpt_sovits'} />}
          <section hidden={page !== 'chat'}>{page === 'chat' && <Chat token={token} />}</section>
          <section hidden={page !== 'providers'}>{visited.includes('providers') && <Providers token={token} />}</section>
          <section hidden={page !== 'sessions'}>{page === 'sessions' && <Sessions token={token} />}</section>
          {page === 'memory' && <MemoryCenter token={token} />}
          <section hidden={page !== 'agents'}>{visited.includes('agents') && <AgentManagement token={token}
            active={page === 'agents'} />}</section>
          {page === 'autonomy' && <Autonomy token={token} />}
          {page === 'automatic-tasks' && <AutomaticTasks token={token} />}
          <section hidden={page !== 'remote-services'}>{visited.includes('remote-services') && <McpServers token={token} />}</section>
        </main></div>}
  </ConfigProvider>;
}
