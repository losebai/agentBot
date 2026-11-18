import { Alert, Button, Empty, Spin, Switch, Tag } from 'antd';
import { ApiOutlined, CheckCircleFilled, CloudServerOutlined, ReloadOutlined, SaveOutlined, SettingOutlined } from '@ant-design/icons';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ApiClient, errorMessage } from '../api';
import { hasPluginConfiguration, isPluginRunning } from '../plugin-runtime';
import type { PluginInfo, SettingsSnapshot } from '../types';

const statusLabels: Record<PluginInfo['status'], string> = {
  disabled: '未启用', prepared: '已准备', running: '运行中', stopped: '已停止', failed: '启动失败',
};

const statusColors: Record<PluginInfo['status'], string> = {
  disabled: 'default', prepared: 'processing', running: 'success', stopped: 'warning', failed: 'error',
};

/** 插件中心统一展示内置目录和启停草稿；安装状态与当前进程状态分别说明。 */
export function Plugins({ token, onConfigure }: {
  token: string; onConfigure?: (id: string) => void;
}) {
  const api = useMemo(() => new ApiClient(token), [token]);
  const [plugins, setPlugins] = useState<PluginInfo[]>([]);
  const [snapshot, setSnapshot] = useState<SettingsSnapshot | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  const controller = useRef<AbortController | null>(null);
  const active = useRef(true);

  /** 刷新会明确放弃草稿，每次只允许最新一次读取改变页面。 */
  async function load() {
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;
    setLoading(true); setError(''); setSaved(false);
    try {
      const [items, settings] = await Promise.all([api.plugins(current.signal), api.settings(current.signal)]);
      if (current.signal.aborted || !active.current) return;
      setPlugins(items); setSnapshot(settings);
      const fixed = settings.fields.some(field => field.name === 'app_enabled_plugins' && field.read_only);
      setSelected(items.filter(item => fixed ? item.enabled : item.saved_enabled).map(item => item.id));
    } catch (failure) {
      if (!current.signal.aborted && active.current) setError(errorMessage(failure));
    } finally {
      if (!current.signal.aborted && active.current) setLoading(false);
    }
  }

  useEffect(() => {
    active.current = true;
    void load();
    // 卸载与 StrictMode 重建均取消旧读取；已提交保存仍由后端完成。
    return () => { active.current = false; controller.current?.abort(); };
  }, [api]);

  // 独立进程的选择由启动命令确定，数据库全局选择仅保留供普通宿主使用。
  const selectionLocked = !!snapshot?.fields.some(field => field.name === 'app_enabled_plugins' && field.read_only);
  const changed = !selectionLocked && plugins.some(item => selected.includes(item.id) !== item.saved_enabled);
  const pendingRestart = plugins.some(item => item.restart_required);

  /** 保存只提交列表和数据库版本，失败保留草稿，不修改当前插件状态。 */
  async function save() {
    if (!snapshot || selectionLocked || saving || !changed) return;
    setSaving(true); setError(''); setSaved(false);
    try {
      const settings = await api.updateSettings(snapshot.database_revision, { app_enabled_plugins: selected });
      if (!active.current) return;
      setSnapshot(settings); setSaved(true);
      const items = await api.plugins();
      if (active.current) setPlugins(items);
    } catch (failure) {
      if (active.current) setError(errorMessage(failure));
    } finally {
      if (active.current) setSaving(false);
    }
  }

  const runningCount = plugins.filter(plugin => plugin.status === 'running').length;
  const enabledCount = plugins.filter(plugin => selected.includes(plugin.id)).length;
  const restartCount = plugins.filter(plugin => plugin.restart_required).length;

  return <div className="page-content plugin-center-page">
    <div className="page-heading plugin-center-heading"><div>
      <p className="eyebrow">EXTENSIONS WORKSPACE</p>
      <h1>插件中心</h1>
      <p>统一管理服务能力、启用状态和插件配置。</p>
    </div>
      <div className="heading-actions">
        <Button icon={<ReloadOutlined />} disabled={saving} loading={loading} onClick={() => void load()}>
          {changed ? '放弃修改并重新加载' : '重新加载'}</Button>
        <Button type="primary" icon={<SaveOutlined />} loading={saving} disabled={loading || !changed}
          onClick={() => void save()}>保存</Button>
      </div></div>
    {error && <Alert message={error} type="error" showIcon className="notice" />}
    {selectionLocked && <Alert type="info" showIcon className="notice"
      message="当前为插件独立进程，启用插件由启动命令固定，此页面仅查看运行状态。" />}
    {saved && <Alert message="插件选择已保存；当前进程保持原状态，请手动重启后端。" type="success" showIcon className="notice" />}
    {pendingRestart && <Alert message="重启后生效" description="使用已有的“服务 → 重启后端”，或手动重启服务。" type="warning" showIcon className="notice" />}
    {loading ? <div className="loading"><Spin /></div> : <>
      <div className="plugin-summary" aria-label="插件概览">
        <div className="plugin-summary-intro"><span className="plugin-summary-icon"><ApiOutlined /></span>
          <div><strong>服务能力</strong><span>当前工作区的内置扩展</span></div></div>
        <div className="plugin-summary-stat"><strong>{enabledCount}</strong><span>已启用</span></div>
        <div className="plugin-summary-stat"><strong>{runningCount}</strong><span>活跃实例</span></div>
        <div className={`plugin-summary-stat ${restartCount ? 'is-warning' : ''}`}><strong>{restartCount}</strong><span>待重启</span></div>
      </div>
      {!plugins.length ? <div className="settings-card plugin-empty"><Empty description="没有可用插件" /></div> : <div className="plugin-grid">
        {plugins.map(plugin => <article className={`plugin-card plugin-card-${plugin.status}`} key={plugin.id}>
          <div className="plugin-card-top"><div className="plugin-card-icon"><CloudServerOutlined /></div>
            <Tag color={statusColors[plugin.status]}>{statusLabels[plugin.status]}</Tag></div>
          <div className="plugin-card-heading"><div><h2>{plugin.name}</h2><code>{plugin.id} · {plugin.version}</code></div>
            <CheckCircleFilled className="plugin-installed-icon" aria-label="已安装" /></div>
          <p className="plugin-card-description">{plugin.description}</p>
          <div className="plugin-card-meta"><Tag>内置插件</Tag><Tag color="green">已安装</Tag>
            <span>当前进程：{plugin.enabled ? '已启用' : '未启用'}</span></div>
          <div className="plugin-card-footer"><div className="plugin-toggle"><Switch id={`plugin-${plugin.id}`} aria-label={`启用 ${plugin.name}`}
            disabled={saving || selectionLocked} checked={selected.includes(plugin.id)} onChange={enabled => {
              setSaved(false);
              setSelected(previous => enabled ? [...previous, plugin.id] : previous.filter(id => id !== plugin.id));
            }} /><span>{selected.includes(plugin.id) ? '启用插件' : '插件已停用'}</span></div>
            {onConfigure && isPluginRunning(plugin) && hasPluginConfiguration(plugin.id)
              && <Button icon={<SettingOutlined />} aria-label={`配置 ${plugin.name}`} onClick={() => onConfigure(plugin.id)}>插件配置</Button>}
          </div>
        </article>)}
      </div>}
    </>}
  </div>;
}
