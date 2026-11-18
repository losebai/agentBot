import { Alert, Button, Spin, Tabs } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import { ApiClient, errorMessage } from '../api';
import { BilibiliPlugin } from '../components/BilibiliPlugin';
import { BilibiliDynamicForm } from '../components/BilibiliDynamicForm';
import { BilibiliPublications } from '../components/BilibiliPublications';
import { ComfyLaunch } from '../components/ComfyLaunch';
import { NapCatPlugin } from '../components/NapCatPlugin';
import { StickerPlugin } from '../components/StickerPlugin';
import { isPluginRunning, pluginConfigurationLabels } from '../plugin-runtime';
import type { ConfigurablePlugin } from '../plugin-runtime';
import type { PluginInfo } from '../types';
import { Settings } from './Settings';

/** 独立配置页离开时只卸载账号组件；运行设置保留草稿，返回时重新核对状态。 */
export function PluginConfiguration({ token, pluginId, active = true }: {
  token: string; pluginId: ConfigurablePlugin; active?: boolean;
}) {
  const api = useMemo(() => new ApiClient(token), [token]);
  const [plugin, setPlugin] = useState<PluginInfo>();
  const [loading, setLoading] = useState(true);
  const [activationValidated, setActivationValidated] = useState(false);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [stickerTab, setStickerTab] = useState('list');
  const [qqTab, setQqTab] = useState('accounts');
  const [bilibiliTab, setBilibiliTab] = useState('account');
  useEffect(() => {
    if (!active) { setActivationValidated(false); return; }
    const controller = new AbortController();
    // 刷新运行状态不能卸载同一插件的设置表单，否则会丢失未保存草稿。
    setLoading(true); setError(''); setActivationValidated(false);
    api.plugins(controller.signal).then(items => {
      if (!controller.signal.aborted) {
        setPlugin(items.find(item => item.id === pluginId)); setActivationValidated(true);
      }
    }).catch(failure => {
      if (!controller.signal.aborted) { setPlugin(undefined); setError(errorMessage(failure)); }
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [api, pluginId, revision, active]);

  // 身份变化时不沿用旧插件状态；普通刷新只有失败或停用才撤销原有配置能力。
  const currentPlugin = plugin?.id === pluginId ? plugin : undefined;
  return <div className={`page-content plugin-configuration-page${pluginId === 'qqbot' ? ' qq-configuration-page' : ''}`} hidden={!active}>
    <div className="page-heading"><h1>{pluginConfigurationLabels[pluginId]}</h1>
      <div className="heading-actions">
        <Button loading={loading} onClick={() => setRevision(value => value + 1)}>刷新状态</Button></div>
    </div>
    {error && <Alert type="error" showIcon message={error} />}
    {loading && !currentPlugin ? <div className="loading"><Spin /></div>
      : error ? null : !currentPlugin || !isPluginRunning(currentPlugin)
        ? <Alert type="info" showIcon message="插件未运行，请在插件中心启用并手动重启后端。" />
        : pluginId === 'bilibili' ? active && activationValidated && <Tabs activeKey={bilibiliTab}
          onChange={setBilibiliTab} items={[
            { key: 'account', label: '账号', children: bilibiliTab === 'account'
              && <div className="settings-card"><BilibiliPlugin api={api} enabled /></div> },
            // 离开时卸载读取及上传组件，避免旧账号或已取消请求继续更新页面。
            { key: 'records', label: '发布记录', children: bilibiliTab === 'records'
              && <BilibiliPublications api={api} /> },
            { key: 'publish', label: '发布图文', children: bilibiliTab === 'publish'
              && <BilibiliDynamicForm api={api} token={token} onPublished={() => setBilibiliTab('records')} /> },
          ]} />
          : pluginId === 'stickers'
            ? <div hidden={!activationValidated}>
              {/* 配置面板首次打开才加载，之后保留草稿；离开列表卸载图库以取消媒体与上传请求。 */}
              <Tabs activeKey={stickerTab} onChange={setStickerTab} items={[
                { key: 'list', label: '列表', children: active && activationValidated
                  && stickerTab === 'list' && <StickerPlugin token={token} /> },
                { key: 'config', label: '配置', children: <Settings token={token}
                  categoryKeys={['stickers']} embedded
                  active={active && activationValidated && stickerTab === 'config'} /> },
              ]} />
            </div>
          : pluginId === 'comfy'
            ? <>{active && activationValidated && <div className="settings-card"><ComfyLaunch api={api} /></div>}
              {/* 状态面板随页面卸载取消轮询，设置表单独立保留未保存草稿。 */}
              <div hidden={!activationValidated}><Settings token={token} categoryKeys={['comfy']} embedded
                active={active && activationValidated} /></div></>
          : pluginId === 'gpt_sovits'
            ? <div hidden={!activationValidated}>
              {/* GPT-SoVITS 只有运行配置，复用统一设置编辑器并按插件运行状态隔离分类。 */}
              <Settings token={token} categoryKeys={['gpt_sovits']} embedded
                active={active && activationValidated} />
            </div>
          : <div hidden={!activationValidated}>
            {/* QQ 账户管理与运行参数分开，扫码流程不会被设置表单遮挡；切换 Tab 保留各自草稿。 */}
            <Tabs activeKey={qqTab} onChange={setQqTab} items={[
              { key: 'accounts', label: '账户列表', children: active && activationValidated && <NapCatPlugin api={api} /> },
              { key: 'config', label: '配置', children: <Settings token={token} categoryKeys={['qq', 'games']} embedded
                active={active && activationValidated && qqTab === 'config'} /> },
            ]} />
          </div>}
  </div>;
}
