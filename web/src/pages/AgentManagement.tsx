import { Tabs } from 'antd';
import { useState } from 'react';
import { AgentEvolutionPage } from './AgentEvolution';
import { Agents } from './Agents';

/** 切换页签保留角色草稿，离开对应页签时取消状态和日志读取。 */
export function AgentManagement({ token, active = true }: { token: string; active?: boolean }) {
  const [tab, setTab] = useState('config');
  return <Tabs className="agent-management" activeKey={tab} onChange={setTab} items={[
    { key: 'config', label: '角色设定', children: <Agents token={token} active={active && tab === 'config'} /> },
    { key: 'evolution', label: '演化日志', children: active && tab === 'evolution' && <AgentEvolutionPage token={token} /> },
  ]} />;
}
