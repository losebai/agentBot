import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiClient } from '../api';
import { useRunningPluginFixture } from '../test-plugins';
import type { SettingField, SettingsSnapshot } from '../types';
import { Settings } from './Settings';

useRunningPluginFixture([]);
afterEach(() => vi.restoreAllMocks());

/** 用离线快照验证快速入口与原分类共享配置，同时保留静态写入权限。 */
function settingsSnapshot(tokenReadOnly = false): SettingsSnapshot {
  const fields: SettingField[] = [
    { name: 'nickname', description: '机器人名称', kind: 'json', value: ['桃桃'] },
    { name: 'chat_system_prompt', description: '系统提示词', kind: 'string', value: '友好回复' },
    { name: 'chat_memory_enabled', description: '会话记忆', kind: 'boolean', value: false },
    { name: 'chat_memory_compression_enabled', description: '会话自动压缩', kind: 'boolean', value: true },
    { name: 'chat_llm_context_max_chars', description: '上下文字符数', kind: 'number', value: 120000 },
    { name: 'chat_blocked_groups', description: '群黑名单', kind: 'json', value: ['123'] },
  ].map(field => ({ ...field, nullable: false, secret_is_set: false,
    restart_required: false, scope: 'runtime', read_only: false } as SettingField));
  fields.push({ name: 'onebot_v11_access_token', description: 'OneBot Token', kind: 'secret',
    value: null, nullable: false, secret_is_set: true, restart_required: true,
    scope: 'static', read_only: tokenReadOnly });
  return { database_revision: 4, applied_revision: 4, restart_required_fields: [],
    startup_revision: 'startup-one', fields };
}

/** 模拟后端成功返回快照；用请求参数核对只提交草稿及所需版本。 */
function mockSettings(snapshot: SettingsSnapshot) {
  vi.spyOn(ApiClient.prototype, 'settings').mockResolvedValue(snapshot);
  return vi.spyOn(ApiClient.prototype, 'updateSettings').mockResolvedValue(snapshot);
}

describe('快速设置', () => {
  it('默认汇集常用项，切换原分类保留草稿，并统一提交提示词、开关和 OneBot 设置', async () => {
    const update = mockSettings(settingsSnapshot());
    render(<Settings token="offline" categoryKeys={['quick', 'basic', 'llm', 'memory', 'reply']} />);
    const nav = await screen.findByRole('navigation', { name: '机器人配置分类' });
    expect(within(nav).getByRole('button', { name: '快速设置' })).toHaveAttribute('aria-current', 'page');
    const prompt = await screen.findByLabelText('系统提示词');
    expect(prompt.tagName).toBe('TEXTAREA');
    expect(screen.queryByText('chat_system_prompt')).not.toBeInTheDocument();
    fireEvent.change(prompt, { target: { value: '简洁自然地回答' } });
    fireEvent.click(screen.getByText('常用开关'));
    fireEvent.click(screen.getByLabelText('会话记忆'));
    expect(screen.getByLabelText('会话自动压缩')).toBeChecked();
    fireEvent.click(screen.getByLabelText('会话自动压缩'));
    fireEvent.click(within(nav).getByRole('button', { name: 'LLM设置' }));
    expect(screen.getByLabelText('系统提示词')).toHaveValue('简洁自然地回答');
    fireEvent.change(screen.getByLabelText('LLM 上下文限制 (K)'), { target: { value: '64' } });
    fireEvent.click(within(nav).getByRole('button', { name: '记忆设置' }));
    expect(screen.getByLabelText('会话记忆')).toBeChecked();
    expect(screen.getByLabelText('会话自动压缩')).not.toBeChecked();
    fireEvent.click(within(nav).getByRole('button', { name: '快速设置' }));
    expect(await screen.findByLabelText('OneBot Token')).toHaveValue('');
    fireEvent.change(screen.getByLabelText('OneBot Token'), { target: { value: 'new-token-for-offline-test' } });
    fireEvent.change(screen.getByLabelText('群黑名单'), { target: { value: '["123", "456"]' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(update).toHaveBeenCalledExactlyOnceWith(4, {
      chat_system_prompt: '简洁自然地回答', chat_memory_enabled: true,
      chat_memory_compression_enabled: false,
      chat_llm_context_max_chars: 64000, onebot_v11_access_token: 'new-token-for-offline-test',
      chat_blocked_groups: ['123', '456'],
    }, 'startup-one'));
  });

  it('搜索自动展开 OneBot 分组；环境覆盖的 Token 只读且不会随运行配置提交', async () => {
    const update = mockSettings(settingsSnapshot(true));
    render(<Settings token="offline" categoryKeys={['quick']} />);
    await screen.findByLabelText('系统提示词');
    fireEvent.change(screen.getByLabelText('搜索配置'), { target: { value: 'OneBot Token' } });
    expect(await screen.findByLabelText('OneBot Token')).toBeDisabled();
    expect(screen.getByLabelText('OneBot Token')).toHaveValue('');
    fireEvent.change(screen.getByLabelText('搜索配置'), { target: { value: '' } });
    fireEvent.change(await screen.findByLabelText('系统提示词'), { target: { value: '新规则' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(update).toHaveBeenCalledExactlyOnceWith(4,
      { chat_system_prompt: '新规则' }, undefined));
  });

  it('静态密钥留空保留原值，启动文件冲突时保留草稿供修正', async () => {
    const update = mockSettings(settingsSnapshot());
    render(<Settings token="offline" categoryKeys={['quick']} />);
    fireEvent.change(await screen.findByLabelText('系统提示词'), { target: { value: '待保存规则' } });
    const token = await screen.findByLabelText('OneBot Token');
    fireEvent.change(token, { target: { value: 'temporary-token' } });
    fireEvent.change(token, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(update).toHaveBeenCalledExactlyOnceWith(4,
      { chat_system_prompt: '待保存规则' }, undefined));
    await waitFor(() => expect(screen.getByRole('button', { name: '保存修改' })).toBeDisabled());
    update.mockRejectedValueOnce(new Error('启动文件已变更，请重新加载'));
    fireEvent.change(token, { target: { value: 'conflicting-token' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    expect(await screen.findByText('启动文件已变更，请重新加载')).toBeVisible();
    expect(token).toHaveValue('conflicting-token');
    expect(update).toHaveBeenLastCalledWith(4, { onebot_v11_access_token: 'conflicting-token' }, 'startup-one');
  });

  it('快速入口优先展示模型角色、提示词和 OneBot，移除决策及主动发言等高级项', async () => {
    const snapshot = settingsSnapshot();
    const extra = (name: string, description: string): SettingField => ({
      name, description, kind: 'boolean', value: false, nullable: false,
      secret_is_set: false, restart_required: false, scope: 'runtime', read_only: false,
    });
    snapshot.fields.push(extra('chat_auto_decision_enabled', '统一自动决策总开关'),
      extra('chat_auto_speak_enabled', '主动发言开关'), extra('chat_job_enabled', '定时任务'));
    mockSettings(snapshot);
    render(<Settings token="offline" categoryKeys={['quick', 'decision']} />);
    await screen.findByLabelText('系统提示词');
    const groups = Array.from(document.querySelectorAll('.quick-settings .ant-collapse-header-text'))
      .map(element => element.textContent);
    expect(groups).toEqual(['模型与身份', '常用提示词', 'OneBot 与访问权限', '常用开关']);
    expect(screen.getByLabelText('OneBot Token')).toBeVisible();
    expect(screen.queryByLabelText('统一自动决策总开关')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('主动发言开关')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('定时任务')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('LLM 上下文限制 (K)')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '自动决策' }));
    expect(await screen.findByLabelText('统一自动决策总开关')).toBeVisible();
  });
});
