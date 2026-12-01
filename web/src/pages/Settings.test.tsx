import { useRunningPluginFixture } from '../test-plugins';
import { chooseSelect, selectDisplay } from '../test-select';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { Settings } from './Settings';
import { ApiClient } from '../api';

useRunningPluginFixture();

const snapshot = {
  database_revision: 1, applied_revision: 1, restart_required_fields: [], startup_revision: 'startup-file-one',
  fields: [
    { name: 'chat_llm_temperature', description: '温度', kind: 'number', value: 0.7,
      nullable: true, secret_is_set: false, restart_required: false },
    { name: 'chat_naraka_default_role_id', description: '默认角色 ID', kind: 'secret', value: null,
      nullable: true, secret_is_set: true, restart_required: false },
  ],
};

describe('配置编辑', () => {
  it('只在定时模式显示 Cron，保存时提交模式和独立档案开关', async () => {
    let submitted: unknown;
    const fields = [
      { name: 'chat_auto_decision_person_profile_enabled', description: '启用人物档案归纳', kind: 'boolean', value: true },
      { name: 'chat_auto_decision_memory_trigger_mode', description: '记忆归纳触发模式', kind: 'string', value: 'message' },
      { name: 'chat_auto_decision_memory_cron', description: '记忆归纳 Cron', kind: 'string', value: '' },
    ].map(field => ({ ...field, nullable: false, secret_is_set: false, restart_required: false }));
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '自动决策' }));
    const mode = await screen.findByLabelText('记忆归纳触发模式');
    expect(screen.queryByLabelText('记忆归纳 Cron')).not.toBeInTheDocument();
    await chooseSelect(mode, '定时模式');
    fireEvent.change(screen.getByLabelText('记忆归纳 Cron'), { target: { value: '0 3 * * *' } });
    fireEvent.click(screen.getByLabelText('启用人物档案归纳'));
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1, values: {
      chat_auto_decision_person_profile_enabled: false,
      chat_auto_decision_memory_trigger_mode: 'cron',
      chat_auto_decision_memory_cron: '0 3 * * *',
    } }));
  });

  it('完整配置可跨非插件分类修改字段并排除插件配置', async () => {
    // 完整配置只提交平台字段，插件字段仍由独立插件页管理。
    vi.mocked(ApiClient.prototype.plugins).mockResolvedValue([]);
    const fields = [
      { name: 'chat_auto_decision_enabled', description: '统一决策', kind: 'boolean', value: true },
      { name: 'chat_llm_temperature', description: '温度', kind: 'number', value: 0.7 },
      { name: 'chat_auto_speak_message_interval_seconds', description: '消息触发间隔', kind: 'number', value: 42 },
      { name: 'chat_system_prompt', description: '系统提示词', kind: 'string', value: '你好' },
      { name: 'nickname', description: '机器人名称', kind: 'json', value: ['桃桃'] },
      { name: 'chat_sticker_vision_prompt', description: '表情识图提示词', kind: 'string', value: '已保存规则' },
      { name: 'onebot_v11_access_token', description: 'OneBot 密钥', kind: 'secret', value: null,
        scope: 'static', read_only: false },
      { name: 'chat_db_password', description: '环境变量数据库密码', kind: 'secret', value: null,
        scope: 'static', read_only: true },
      { name: 'app_enabled_plugins', description: '已保存插件选择', kind: 'json', value: ['qqbot'] },
    ].map(field => ({ ...field, nullable: true, secret_is_set: field.kind === 'secret', restart_required: false }));
    const fetcher = vi.fn(async (_url, _options?: RequestInit) => Response.json({ ...snapshot, fields }));
    vi.stubGlobal('fetch', fetcher);
    render(<Settings token="offline-token" complete />);
    const categories = screen.getByLabelText('机器人配置分类');
    await screen.findByLabelText('系统提示词');
    expect(screen.queryByLabelText('机器人名称')).not.toBeInTheDocument();
    expect(within(categories).queryByText('QQ')).not.toBeInTheDocument();
    expect(within(categories).queryByText('Comfy')).not.toBeInTheDocument();
    expect(within(categories).queryByText('表情包设置')).not.toBeInTheDocument();
    expect(within(categories).queryByText('GPT-SoVITS')).not.toBeInTheDocument();
    fireEvent.click(within(categories).getByText('基础设置'));
    expect(await screen.findByLabelText('环境变量数据库密码')).toBeDisabled();
    expect(screen.queryByLabelText('已保存插件选择')).not.toBeInTheDocument();
    fireEvent.click(within(categories).getByText('LLM设置'));
    fireEvent.change(screen.getByLabelText('温度'), { target: { value: '0.8' } });
    fireEvent.click(within(categories).getByText('自动回复设置'));
    expect(screen.getByLabelText('消息触发间隔')).toHaveValue(42);
    fireEvent.change(screen.getByLabelText('消息触发间隔'), { target: { value: '45' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await screen.findByText('配置已保存；请查看应用版本与重启提示。');
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher).toHaveBeenLastCalledWith('/api/v1/settings', expect.objectContaining({ method: 'PATCH' }));
    expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body))).toEqual({
      expected_revision: 1, values: {
        chat_llm_temperature: 0.8,
        chat_auto_speak_message_interval_seconds: 45,
      },
    });
    expect(screen.getByRole('button', { name: '保存修改' })).toBeDisabled();
  });

  it('主动问候选择频率后只提交编辑的机器人、主人和目标群', async () => {
    let submitted: unknown;
    const fields = [
      { name: 'chat_greeting_frequency', description: '主动问候频率', kind: 'string', value: 'off',
        nullable: false, secret_is_set: false, restart_required: false },
      { name: 'chat_greeting_bot_id', description: '主动问候发送机器人 QQ 号', kind: 'secret', value: null,
        nullable: true, secret_is_set: false, restart_required: false },
      { name: 'chat_greeting_owner_id', description: '主动问候主人 QQ 号', kind: 'string', value: null,
        nullable: true, secret_is_set: false, restart_required: false },
      { name: 'chat_greeting_groups', description: '主动问候目标群列表', kind: 'json', value: ['20001'],
        nullable: false, secret_is_set: false, restart_required: false },
    ];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '自动回复设置' }));
    await chooseSelect(screen.getByLabelText('主动问候频率'), '低频（1 小时）');
    await chooseSelect(screen.getByLabelText('主动问候频率'), '高频（10 分钟）');
    await chooseSelect(screen.getByLabelText('主动问候频率'), '中频（30 分钟）');
    fireEvent.change(screen.getByLabelText('主动问候发送机器人 QQ 号'), {
      target: { value: '90001' },
    });
    fireEvent.change(screen.getByLabelText('主动问候主人 QQ 号'), {
      target: { value: '10001' },
    });
    expect(screen.getByLabelText('主动问候目标群列表')).toHaveValue('20001');
    fireEvent.change(screen.getByLabelText('主动问候目标群列表'), {
      target: { value: '20001\n20002,20003' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1, values: {
      chat_greeting_frequency: 'medium', chat_greeting_bot_id: '90001',
      chat_greeting_owner_id: '10001', chat_greeting_groups: ['20001', '20002', '20003'],
    } }));
  });


  it.each([
    ['chat_memory_enabled', '是否启用会话心智记忆', '是否启用会话自动压缩'],
    ['chat_memory_compression_enabled', '是否启用会话自动压缩', '是否启用会话心智记忆'],
  ])('记忆设置独立提交 %s，不联动另一开关', async (name, label, otherLabel) => {
    let submitted: unknown;
    const fields = [
      { name: 'chat_memory_enabled', description: '是否启用会话心智记忆', kind: 'boolean', value: false },
      { name: 'chat_memory_compression_enabled', description: '是否启用会话自动压缩', kind: 'boolean', value: false },
    ].map(field => ({ ...field, nullable: false, secret_is_set: false, restart_required: false }));
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '记忆设置' }));
    fireEvent.click(await screen.findByLabelText(label));
    expect(screen.getByLabelText(label)).toBeChecked();
    expect(screen.getByLabelText(otherLabel)).not.toBeChecked();
    expect(screen.getByText(/不影响自动压缩和独立的标签记忆工具/)).toBeVisible();
    expect(screen.getByText(/关闭后仍按历史轮数和字符上限强制裁剪/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1, values: { [name]: true } }));
  });

  it.each([
    ['chat_auto_decision_knowledge_enabled', '启用知识收录判断', false, /不控制回复、任务执行或人格变化/],
    ['chat_auto_decision_mood_enabled', '启用 Agent 心情', true, /自动回复、主动问候和人物档案不受影响/],
  ] as const)('%s 可独立切换，保存时不改动总决策', async (name, description, initial, help) => {
    let submitted: unknown;
    const fields = [
      { name: 'chat_auto_decision_enabled', description: '统一自动决策总开关', kind: 'boolean', value: false },
      { name, description, kind: 'boolean', value: initial },
      { name: 'chat_auto_decision_model', description: '统一自动决策模型', kind: 'string', value: 'model:1' },
    ].map(field => ({ ...field, nullable: false, secret_is_set: false, restart_required: false }));
    vi.stubGlobal('fetch', vi.fn(async (url, init) => {
      if (String(url).includes('/ai/models?')) return Response.json({ items: [], next_cursor: null });
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '自动决策' }));
    fireEvent.click(await screen.findByLabelText(description));
    expect(screen.getByLabelText('统一自动决策总开关')).not.toBeChecked();
    expect(screen.getByText(help)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      values: { [name]: !initial } }));
  });

  it('决策只在独立分类编辑，切换快速设置仍保留草稿和原回复提示词', async () => {
    let submitted: unknown;
    const fields = [
      { name: 'chat_auto_decision_enabled', description: '统一自动决策总开关', kind: 'boolean', value: false },
      { name: 'chat_auto_decision_model', description: '统一自动决策模型', kind: 'string', value: '' },
      { name: 'chat_auto_decision_prompt', description: '统一自动决策提示词', kind: 'string', value: '总规则' },
      { name: 'chat_auto_decision_timeout_seconds', description: '统一自动决策超时秒数', kind: 'number', value: 30 },
      { name: 'chat_auto_speak_decision_backend', description: '自动发言决策后端', kind: 'string', value: 'llm' },
      { name: 'chat_auto_speak_llm_prompt', description: '旧发言提示词', kind: 'string', value: '旧规则' },
    ].map(field => ({ ...field, nullable: false, secret_is_set: false, restart_required: false }));
    vi.stubGlobal('fetch', vi.fn(async (url, init) => {
      if (String(url).includes('/ai/models?')) return Response.json({ items: [{ id: 1,
        reference: 'model:1', alias: '决策模型', enabled: true, provider_id: 1,
        provider_name: '离线供应商', upstream_model: 'decision', revision: 1 }], next_cursor: null });
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '自动决策' }));
    fireEvent.click(await screen.findByLabelText('统一自动决策总开关'));
    await chooseSelect(screen.getByLabelText('统一自动决策模型'), 'decision');
    expect(screen.queryByLabelText('统一自动决策提示词')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('统一自动决策超时秒数'), { target: { value: '15' } });
    fireEvent.click(screen.getByRole('button', { name: '快速设置' }));
    expect(screen.queryByLabelText('统一自动决策超时秒数')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('统一自动决策提示词')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '自动决策' }));
    expect(await screen.findByLabelText('统一自动决策超时秒数')).toHaveValue(15);
    fireEvent.click(screen.getByRole('button', { name: '自动回复设置' }));
    const originalPrompt = screen.getByLabelText('旧发言提示词');
    expect(originalPrompt).toHaveValue('旧规则');
    fireEvent.change(originalPrompt, { target: { value: '保留之前的回复方式' } });
    expect(screen.queryByLabelText('自动发言决策后端')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1, values: {
      chat_auto_decision_enabled: true, chat_auto_decision_model: 'model:1',
      chat_auto_speak_llm_prompt: '保留之前的回复方式', chat_auto_decision_timeout_seconds: 15,
    } }));
  });

  it('自动发言补充规则可留空并提示两种触发的消息来源', async () => {
    let submitted: unknown;
    const fields = [{ name: 'chat_auto_speak_prompt', description: '自动发言补充规则',
      kind: 'string', value: '原有规则', nullable: false, secret_is_set: false,
      restart_required: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '自动回复设置' }));
    const prompt = await screen.findByLabelText('自动发言补充规则');
    expect(prompt.tagName).toBe('TEXTAREA');
    expect(screen.getByText(/message 使用触发时消息，interval 使用群里最新有效消息/)).toBeInTheDocument();
    fireEvent.change(prompt, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      values: { chat_auto_speak_prompt: '' } }));
  });

  it('自动回复分类可编辑和保存多条回复规则', async () => {
    let submitted: unknown;
    const fields = [
      { name: 'chat_multi_reply_enabled', description: '自动多条回复', kind: 'boolean', value: false },
      { name: 'chat_multi_reply_max_messages', description: '最多消息数', kind: 'number', value: 3 },
      { name: 'chat_multi_reply_interval_seconds', description: '消息间隔', kind: 'number', value: 1 },
      { name: 'chat_multi_reply_prompt', description: '分条提示词', kind: 'string', value: '按语义分条' },
    ].map(field => ({ ...field, nullable: false, secret_is_set: false, restart_required: false }));
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '自动回复设置' }));
    fireEvent.click(await screen.findByLabelText('自动多条回复'));
    fireEvent.change(screen.getByLabelText('最多消息数'), { target: { value: '4' } });
    fireEvent.change(screen.getByLabelText('消息间隔'), { target: { value: '0.5' } });
    const prompt = screen.getByLabelText('分条提示词');
    expect(prompt.tagName).toBe('TEXTAREA');
    fireEvent.change(prompt, { target: { value: '完整意思一条\n短回答只发一条' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1, values: {
      chat_multi_reply_enabled: true, chat_multi_reply_max_messages: 4,
      chat_multi_reply_interval_seconds: 0.5, chat_multi_reply_prompt: '完整意思一条\n短回答只发一条',
    } }));
  });

  it.each(['string', 'json'])('对象配置类型为 %s 时显示格式化 JSON，保存对象而非字符串', async kind => {
    let submitted: unknown;
    const replies = { '早上好': '早安！', '晚安': '好梦' };
    const fields = [{ name: 'chat_keyword_at_replies', description: '关键词回复规则', kind,
      value: replies, nullable: false, secret_is_set: false, restart_required: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '自动回复设置' }));
    const control = await screen.findByLabelText('关键词回复规则');
    expect(control.tagName).toBe('TEXTAREA');
    expect(control).toHaveValue(JSON.stringify(replies, null, 2));
    expect(control).not.toHaveValue('[object Object]');
    fireEvent.change(control, { target: { value: '{"你好":"你好呀！"}' } });
    fireEvent.click(await screen.findByRole('button', { name: 'QQ' }));
    fireEvent.click(await screen.findByRole('button', { name: '自动回复设置' }));
    expect(screen.getByLabelText('关键词回复规则')).toHaveValue('{"你好":"你好呀！"}');
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      values: { chat_keyword_at_replies: { '你好': '你好呀！' } } }));
  });

  /** 主仓单实例仍能编辑同一组 QQ 业务值，不依赖租户接口。 */
  it('单实例按已有分类保存 QQ 访问策略和发言目标群', async () => {
    const fields = [
      { name: 'chat_allow_all', description: '接受所有私聊', kind: 'boolean', value: false },
      { name: 'chat_allowed_users', description: '私聊白名单', kind: 'json', value: [] },
      { name: 'chat_blocked_users', description: '用户黑名单', kind: 'json', value: [] },
      { name: 'chat_blocked_groups', description: '群黑名单', kind: 'json', value: [] },
      { name: 'chat_auto_speak_groups', description: '自动发言目标群', kind: 'json', value: [] },
    ];
    const fetcher = vi.fn(async (_url, init?: RequestInit) => Response.json({ ...snapshot, fields }));
    vi.stubGlobal('fetch', fetcher);
    render(<Settings token="offline-token" categoryKeys={['qq', 'reply']} />);
    fireEvent.click(await screen.findByLabelText('接受所有私聊'));
    fireEvent.change(screen.getByLabelText('私聊白名单'), { target: { value: '["12321"]' } });
    fireEvent.change(screen.getByLabelText('用户黑名单'), { target: { value: '["12322"]' } });
    fireEvent.change(screen.getByLabelText('群黑名单'), { target: { value: '["20001"]' } });
    fireEvent.click(screen.getByRole('button', { name: '自动回复设置' }));
    fireEvent.change(screen.getByLabelText('自动发言目标群'), { target: { value: '["20002"]' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await screen.findByText('配置已保存；请查看应用版本与重启提示。');
    const writes = fetcher.mock.calls.filter(([, init]) => init?.method === 'PATCH');
    expect(writes).toHaveLength(1);
    expect(writes[0][0]).toBe('/api/v1/settings');
    expect(JSON.parse(String(writes[0][1]?.body))).toEqual({ expected_revision: 1, values: {
      chat_allow_all: true, chat_allowed_users: ['12321'], chat_blocked_users: ['12322'],
      chat_blocked_groups: ['20001'], chat_auto_speak_groups: ['20002'],
    } });
  });

  it('旧元数据把数组标为数值时仍显示 JSON，非法 JSON 保留草稿且不发送请求', async () => {
    let submitted = false;
    const fields = [{ name: 'chat_auto_speak_groups', description: '自动发言群', kind: 'number',
      value: ['123456', '789012'], nullable: false, secret_is_set: false, restart_required: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = true;
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '自动回复设置' }));
    const control = await screen.findByLabelText('自动发言群');
    expect(control.tagName).toBe('TEXTAREA');
    expect(control).toHaveValue(JSON.stringify(fields[0].value, null, 2));
    fireEvent.change(control, { target: { value: '[not JSON' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await screen.findByRole('alert');
    expect(submitted).toBe(false);
    expect(control).toHaveValue('[not JSON');
  });

  it('机器人名称按行编辑并以名称列表保存，清空后关闭名字触发', async () => {
    let submitted: unknown;
    const fields = [{name: 'nickname', description: '机器人名称与触发别名', kind: 'json',
      value: ['桃桃', '小桃'], nullable: false, secret_is_set: false, restart_required: false,
      scope: 'runtime', read_only: false}];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({...snapshot, fields});
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: 'QQ' }));
    const names = await screen.findByLabelText('机器人名称与触发别名');
    expect(names).toBeEnabled();
    expect(names).toHaveValue('桃桃\n小桃');
    fireEvent.change(names, {target: {value: ' 新名字 \n\n 新别名 '}});
    fireEvent.click(screen.getByRole('button', {name: '保存修改'}));
    await waitFor(() => expect(submitted).toEqual({expected_revision: 1,
      values: {nickname: ['新名字', '新别名']}}));
    await waitFor(() => expect(screen.getByRole('button', {name: '保存修改'})).toBeDisabled());
    fireEvent.change(names, {target: {value: ''}});
    fireEvent.click(screen.getByRole('button', {name: '保存修改'}));
    await waitFor(() => expect(submitted).toEqual({expected_revision: 1, values: {nickname: []}}));
  });

  it.each([null, 'none', 'high'])('可选推理强度 %s 能保留原值并显式清除为 null', async initial => {
    let submitted: unknown;
    const fields = [{ name: 'chat_llm_reasoning_effort', description: 'LLM 推理强度 (可选)', kind: 'string',
      value: initial, nullable: true, secret_is_set: false, restart_required: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') {
        submitted = JSON.parse(init.body);
        fields[0].value = JSON.parse(init.body).values.chat_llm_reasoning_effort;
      }
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(screen.getByText('LLM设置', { selector: 'button' }));
    const control = await screen.findByLabelText('LLM 推理强度 (可选)');
    expect(selectDisplay(control)).toHaveTextContent(initial === null ? '未设置（使用模型默认）' : initial === 'none' ? '关闭推理' : '高');
    const selected = initial === 'none' ? 'high' : 'none';
    await chooseSelect(control, selected === 'high' ? '高' : '关闭推理');
    fireEvent.click(screen.getByText('保存修改').closest('button')!);
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      values: { chat_llm_reasoning_effort: selected } }));
    await waitFor(() => expect(screen.getByText('保存修改').closest('button')!).toBeDisabled());
    await chooseSelect(control, '未设置（使用模型默认）');
    fireEvent.click(screen.getByText('保存修改').closest('button')!);
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      values: { chat_llm_reasoning_effort: null } }));
  });

  it('基础设置中的静态端口和会话密钥只读并提示重启', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ ...snapshot, fields: [
      ...snapshot.fields,
      { name: 'port', description: '监听端口', kind: 'number', value: 8080,
        nullable: false, secret_is_set: false, restart_required: true,
        scope: 'static', read_only: true },
      { name: 'chat_session_secret', description: '会话密钥', kind: 'secret', value: null,
        nullable: false, secret_is_set: true, restart_required: true,
        scope: 'static', read_only: true },
    ] })));
    render(<Settings token="offline-token" />);
    expect(await screen.findByLabelText('监听端口')).toBeDisabled();
    expect(screen.getByLabelText('会话密钥')).toBeDisabled();
    expect(screen.getByText(/启动配置保存后/)).toBeInTheDocument();
    expect(screen.getAllByText('重启生效')).toHaveLength(2);
    expect(screen.getByRole('button', { name: '保存修改' })).toBeDisabled();
    expect(screen.queryByLabelText('温度')).not.toBeInTheDocument();
  });

  it('环境变量覆盖时 数据库密码 只读脱敏，不生成页面草稿', async () => {
    const fields = [
      { name: 'chat_db_password', description: '数据库密码', kind: 'secret', value: null,
        nullable: false, secret_is_set: true, restart_required: true,
        scope: 'static', read_only: true },
      { name: 'chat_session_secret', description: '会话密钥', kind: 'secret', value: null,
        nullable: false, secret_is_set: true, restart_required: true,
        scope: 'static', read_only: true },
    ];
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ ...snapshot, fields })));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '基础设置' }));
    const control = await screen.findByLabelText('数据库密码');
    expect(control).toBeDisabled();
    expect(control).toHaveValue('');
    expect(screen.getAllByText(/此字段由启动环境提供/).length).toBeGreaterThan(0);
    expect(screen.getAllByText('重启生效').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: '保存修改' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '基础设置' }));
    expect(await screen.findByLabelText('会话密钥')).toBeDisabled();
  });

  it('静态端口、数据库密码与动态草稿一起提交版本，静态密钥留空保留原值', async () => {
    let submitted: unknown;
    const fields = [...snapshot.fields,
      { name: 'chat_db_password', description: '数据库密码', kind: 'secret', value: null,
        nullable: false, secret_is_set: true, restart_required: true,
        scope: 'static', read_only: false },
      { name: 'chat_session_secret', description: '会话密钥', kind: 'secret', value: null,
        nullable: false, secret_is_set: true, restart_required: true,
        scope: 'static', read_only: false },
      { name: 'port', description: '监听端口', kind: 'number', value: 8080,
        nullable: false, secret_is_set: false, restart_required: true,
        scope: 'static', read_only: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') {
        submitted = JSON.parse(init.body);
        return Response.json({ ...snapshot, fields, database_revision: 2,
          startup_revision: 'startup-file-two', restart_required_fields: ['chat_db_password', 'port'] });
      }
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    const session = await screen.findByLabelText('会话密钥');
    expect(session).toBeEnabled();
    fireEvent.change(session, { target: { value: 'temporary-session-secret' } });
    fireEvent.change(session, { target: { value: '' } });
    fireEvent.change(screen.getByLabelText('数据库密码'), { target: { value: 'temporary-database-password' } });
    fireEvent.change(screen.getByLabelText('数据库密码'), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText('监听端口'), { target: { value: '9090' } });
    fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
    fireEvent.change(screen.getByLabelText('温度'), { target: { value: '0.4' } });
    fireEvent.click(await screen.findByRole('button', { name: '基础设置' }));
    const control = screen.getByLabelText('数据库密码');
    expect(control).toBeEnabled();
    expect(control).toHaveValue('');
    fireEvent.change(control, { target: { value: 'new-static-token-at-least-thirty-two-characters' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1, startup_revision: 'startup-file-one',
      values: { chat_llm_temperature: 0.4, chat_db_password: 'new-static-token-at-least-thirty-two-characters', port: 9090 } }));
    expect(await screen.findByText('需要重启：chat_db_password, port')).toBeInTheDocument();
    expect(control).toHaveValue('');
  });

  it('仅修改静态端口也提交启动文件版本，冲突保留草稿', async () => {
    let submitted: unknown;
    const fields = [{ name: 'port', description: '监听端口', kind: 'number', value: 8080,
      nullable: false, secret_is_set: false, restart_required: true, scope: 'static', read_only: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') {
        submitted = JSON.parse(init.body);
        return Response.json({ code: 'STARTUP_CONFLICT', message: '启动文件已被修改，请重新加载' }, { status: 409 });
      }
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.change(await screen.findByLabelText('监听端口'), { target: { value: '9090' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    expect(await screen.findByText('启动文件已被修改，请重新加载')).toBeInTheDocument();
    expect(screen.getByLabelText('监听端口')).toHaveValue(9090);
    expect(submitted).toEqual({ expected_revision: 1, startup_revision: 'startup-file-one', values: { port: 9090 } });
  });

  it('可空静态密钥手动留空保留，明确清除才提交 null 和启动文件版本', async () => {
    let submitted: unknown;
    const fields = [{ name: 'optional_startup_secret', description: '可空启动密钥', kind: 'secret', value: null,
      nullable: true, secret_is_set: true, restart_required: true, scope: 'static', read_only: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '基础设置' }));
    const control = await screen.findByLabelText('可空启动密钥');
    expect(control).toBeEnabled();
    fireEvent.change(control, { target: { value: 'temporary-signature-secret' } });
    fireEvent.change(control, { target: { value: '' } });
    expect(screen.getByRole('button', { name: '保存修改' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '清除此密钥' }));
    expect(control).toHaveValue('');
    expect(screen.getByText(/已标记清除此密钥/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      startup_revision: 'startup-file-one', values: { optional_startup_secret: null } }));
  });

  it('清空可编辑数据库密码后移除该草稿，保存其他修改不发送启动文件版本', async () => {
    let submitted: unknown;
    const fields = [...snapshot.fields,
      { name: 'chat_db_password', description: '数据库密码', kind: 'secret', value: null,
        nullable: false, secret_is_set: true, restart_required: true,
        scope: 'static', read_only: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '基础设置' }));
    const control = await screen.findByLabelText('数据库密码');
    expect(control).toBeEnabled();
    fireEvent.change(control, { target: { value: 'temporary-static-token' } });
    expect(screen.getByRole('button', { name: '保存修改' })).toBeEnabled();
    fireEvent.change(control, { target: { value: '' } });
    expect(screen.getByRole('button', { name: '保存修改' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
    fireEvent.change(screen.getByLabelText('温度'), { target: { value: '0.4' } });
    fireEvent.click(await screen.findByRole('button', { name: '基础设置' }));
    fireEvent.change(screen.getByLabelText('数据库密码'), { target: { value: 'temporary-static-token' } });
    fireEvent.change(screen.getByLabelText('数据库密码'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1, values: { chat_llm_temperature: 0.4 } }));
  });

  it('只读数据库密码不创建或提交网页草稿，跨分类保存保留其他修改', async () => {
    let submitted: unknown;
    const fields = [...snapshot.fields,
      { name: 'chat_db_password', description: '数据库密码', kind: 'secret', value: null,
        nullable: false, secret_is_set: true, restart_required: true,
        scope: 'static', read_only: true }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(await screen.findByRole('button', { name: '基础设置' }));
    const control = await screen.findByLabelText('数据库密码');
    expect(control).toBeDisabled();
    // 即使人为触发表单事件，只读权限也不能生成 Token 草稿。
    fireEvent.change(control, { target: { value: 'temporary-token' } });
    fireEvent.change(control, { target: { value: '' } });
    expect(screen.getByRole('button', { name: '保存修改' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
    fireEvent.change(await screen.findByLabelText('温度'), { target: { value: '0.4' } });
    fireEvent.click(await screen.findByRole('button', { name: '基础设置' }));
    expect(screen.getByLabelText('数据库密码')).toHaveValue('');
    // 只读秘密的事件不影响已经编辑的其他分类草稿。
    fireEvent.change(screen.getByLabelText('数据库密码'), { target: { value: 'temporary-token' } });
    fireEvent.change(screen.getByLabelText('数据库密码'), { target: { value: '' } });
    expect(screen.getByRole('button', { name: '保存修改' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      values: { chat_llm_temperature: 0.4 } }));
  });

  it('记忆、QQ 接入、自动回复与游戏资讯独立展示，搜索只筛选当前分类', async () => {
    const fields = [
      { name: 'chat_max_sessions', description: '最大会话数', kind: 'number', value: 1000 },
      { name: 'future_setting', description: '新配置', kind: 'string', value: '默认基础' },
      { name: 'chat_python_agent_code', description: 'Agent 预设', kind: 'string', value: 'main' },
      { name: 'chat_memory_enabled', description: '会话记忆', kind: 'boolean', value: true },
      { name: 'chat_tagged_memory_enabled', description: '标签记忆', kind: 'boolean', value: false },
      { name: 'chat_history_turns', description: '历史保留轮数', kind: 'number', value: 6 },
      { name: 'chat_memory_compression_max_tokens', description: '记忆压缩 Token', kind: 'number', value: 1024 },
      { name: 'chat_vision_model', description: '图片理解模型', kind: 'string', value: 'vision' },
      { name: 'chat_image_model', description: '图片生成模型名称', kind: 'string', value: 'gpt-image-1' },
      { name: 'chat_image_recognition_enabled', description: '图片识别', kind: 'boolean', value: true },
      { name: 'chat_mention_tool_enabled', description: '群成员 AT 工具', kind: 'boolean', value: true },
      { name: 'chat_allowed_groups', description: '群访问列表', kind: 'json', value: [] },
      { name: 'chat_auto_speak_enabled', description: '自动发言', kind: 'boolean', value: false },
      { name: 'chat_keyword_at_replies', description: '关键词自动回复', kind: 'json', value: {} },
      { name: 'chat_cooldown_seconds', description: '聊天冷却', kind: 'number', value: 1 },
      { name: 'chat_group_recent_context_enabled', description: '群近期上下文', kind: 'boolean', value: false },
      { name: 'chat_naraka_cookie', description: '永劫账号 Cookie', kind: 'secret', value: null },
      { name: 'chat_naraka_cooldown_seconds', description: '永劫查询冷却', kind: 'number', value: 5 },
      { name: 'command_start', description: '命令前缀', kind: 'json', value: ['/'],
        scope: 'static', read_only: true, restart_required: true },
      { name: 'chat_local_workflow_base_url', description: 'Comfy 服务地址', kind: 'string', value: 'http://127.0.0.1:8188' },
      { name: 'chat_image_generation_enabled', description: '图片生成', kind: 'boolean', value: true },
    ].map(field => ({ nullable: false, secret_is_set: false, restart_required: false,
      scope: 'runtime', read_only: false, ...field }));
    vi.stubGlobal('fetch', vi.fn(async url => Response.json(String(url).includes('/ai/models?')
      ? { items: [{provider_name: '测试供应商', reference: `model:${1}`, provider_id: 1, upstream_model: 'vision', revision: 1,  id: 1, alias: 'vision', enabled: true },
        {provider_name: '测试供应商', reference: `model:${2}`, provider_id: 1, upstream_model: 'gpt-image-1', revision: 1,  id: 2, alias: 'gpt-image-1', enabled: true }], next_cursor: null }
      : { ...snapshot, fields })));
    render(<Settings token="offline-token" />);
    const navigation = screen.getByRole('navigation', { name: '机器人配置分类' });
    await within(navigation).findByRole('button', { name: 'QQ' });
    expect(within(navigation).getAllByRole('button').map(button => button.textContent)).toEqual([
      '快速设置', '自动决策', '基础设置', 'LLM设置', '记忆设置', 'QQ', '自动回复设置', '游戏资讯设置', 'Comfy',
    ]);
    expect(await screen.findByLabelText('最大会话数')).toBeInTheDocument();
    expect(screen.getByLabelText('新配置')).toBeInTheDocument();
    fireEvent.click(within(navigation).getByRole('button', { name: 'LLM设置' }));
    // 旧模型字段不再显示，模型绑定统一在角色管理中配置。
    for (const label of ['图片理解模型', '图片生成模型名称']) {
      expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    }
    for (const label of ['角色 选择', '图片识别', '图片生成']) {
      expect(screen.getByLabelText(label)).toBeInTheDocument();
    }
    for (const label of ['会话记忆', '标签记忆', '历史保留轮数', '记忆压缩 Token']) {
      expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    }
    fireEvent.click(within(navigation).getByRole('button', { name: '记忆设置' }));
    for (const label of ['会话记忆', '标签记忆', '历史保留轮数', '记忆压缩 Token']) {
      expect(screen.getByLabelText(label)).toBeEnabled();
    }
    expect(screen.getByText(/存储上限 6 轮.*目标为 6 条消息，约 3 轮/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('历史保留轮数'), { target: { value: '40' } });
    expect(screen.getByText(/存储上限 40 轮.*目标为 40 条消息，约 20 轮/)).toBeInTheDocument();
    expect(screen.getByText(/单次请求还受 100 条消息总上限约束/)).toBeInTheDocument();
    expect(screen.queryByLabelText('角色 选择')).not.toBeInTheDocument();
    fireEvent.click(within(navigation).getByRole('button', { name: 'QQ' }));
    expect(screen.getByLabelText('群成员 AT 工具')).toBeEnabled();
    expect(screen.queryByLabelText('群访问列表')).not.toBeInTheDocument();
    expect(screen.getByLabelText('命令前缀')).toBeDisabled();
    expect(screen.queryByLabelText('自动发言')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('永劫账号 Cookie')).not.toBeInTheDocument();
    fireEvent.click(within(navigation).getByRole('button', { name: '自动回复设置' }));
    for (const label of ['自动发言', '关键词自动回复', '聊天冷却', '群近期上下文']) {
      expect(screen.getByLabelText(label)).toBeEnabled();
    }
    expect(screen.queryByLabelText('群访问列表')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('永劫查询冷却')).not.toBeInTheDocument();
    fireEvent.click(within(navigation).getByRole('button', { name: '游戏资讯设置' }));
    expect(screen.getByLabelText('永劫账号 Cookie')).toHaveValue('');
    expect(screen.getByLabelText('永劫查询冷却')).toBeEnabled();
    expect(screen.queryByLabelText('聊天冷却')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('自动发言')).not.toBeInTheDocument();
    fireEvent.click(within(navigation).getByRole('button', { name: 'Comfy' }));
    expect(screen.getByLabelText('Comfy 服务地址')).toBeInTheDocument();
    expect(screen.queryByLabelText('图片生成')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('图片生成模型名称')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('图片识别')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: '搜索配置' }), { target: { value: '图片' } });
    expect(screen.queryByLabelText('图片生成')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('图片理解模型')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Comfy 服务地址')).not.toBeInTheDocument();
  });

  it('跨分类保留草稿并一起提交可写字段', async () => {
    let submitted: unknown;
    const fields = [...snapshot.fields,
      { name: 'chat_memory_max_chars', description: '心智记忆最大字符数', kind: 'number', value: 2000,
        nullable: false, secret_is_set: false, restart_required: false,
        scope: 'runtime', read_only: false },
      { name: 'chat_auto_speak_interval_seconds', description: '自动发言间隔', kind: 'number', value: 3600,
        nullable: false, secret_is_set: false, restart_required: false,
        scope: 'runtime', read_only: false },
      { name: 'nickname', description: '机器人名称', kind: 'json', value: ['桃桃'],
        nullable: false, secret_is_set: false, restart_required: false,
        scope: 'runtime', read_only: false }];
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') submitted = JSON.parse(init.body);
      return Response.json({ ...snapshot, fields });
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(screen.getByText('LLM设置', { selector: 'button' }));
    fireEvent.change(await screen.findByLabelText('温度'), { target: { value: '0.4' } });
    fireEvent.click(screen.getByText('记忆设置', { selector: 'button' }));
    fireEvent.change(screen.getByLabelText('心智记忆最大字符数'), { target: { value: '3000' } });
    fireEvent.click(screen.getByText('QQ', { selector: 'button' }));
    fireEvent.change(screen.getByLabelText('机器人名称'), { target: { value: '小桃' } });
    fireEvent.click(screen.getByText('自动回复设置', { selector: 'button' }));
    fireEvent.change(screen.getByLabelText('自动发言间隔'), { target: { value: '1800' } });
    fireEvent.click(screen.getByText('游戏资讯设置', { selector: 'button' }));
    fireEvent.change(screen.getByLabelText('默认角色 ID'), { target: { value: 'game-role' } });
    fireEvent.click(screen.getByText('LLM设置', { selector: 'button' }));
    expect(screen.getByLabelText('温度')).toHaveValue(0.4);
    fireEvent.click(screen.getByText('保存修改').closest('button')!);
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      values: { chat_llm_temperature: 0.4, nickname: ['小桃'],
        chat_memory_max_chars: 3000,
        chat_auto_speak_interval_seconds: 1800, chat_naraka_default_role_id: 'game-role' } }));
  });

  it('只发送已编辑字段，保留未编辑密钥并显示保存与应用版本', async () => {
    let submitted: unknown;
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
      if (init?.method === 'PATCH') {
        submitted = JSON.parse(init.body);
        return Response.json({ ...snapshot, database_revision: 2,
          restart_required_fields: ['port'] });
      }
      return Response.json(snapshot);
    }));
    render(<Settings token="offline-token" />);
    fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
    fireEvent.change(await screen.findByLabelText('温度'), { target: { value: '0.4' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(submitted).toEqual({ expected_revision: 1,
      values: { chat_llm_temperature: 0.4 } }));
    expect(await screen.findByText(/数据库版本 2/)).toBeInTheDocument();
    expect(screen.getByText(/需要重启：port/)).toBeInTheDocument();
  });

  it('QQ 通用表单不再展示全局 OneBot 地址或密钥', async () => {
    const fields = [
      ...['onebot_v11_access_token', 'onebot_v11_secret', 'onebot_v11_ws_urls',
        'onebot_v11_api_roots', 'onebot_v11_accounts', 'onebot_v11_account_tokens'].map(name => ({
        name, description: name, kind: 'string', value: '', nullable: false,
        secret_is_set: false, restart_required: true,
      })),
      { name: 'nickname', description: '机器人名称', kind: 'json', value: ['桃桃'],
        nullable: false, secret_is_set: false, restart_required: false },
    ];
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ ...snapshot, fields })));
    render(<Settings token="offline-token" categoryKeys={['qq']} />);
    expect(await screen.findByLabelText('机器人名称')).toHaveValue('桃桃');
    for (const field of fields.slice(0, -1)) {
      expect(screen.queryByLabelText(field.description)).not.toBeInTheDocument();
    }
  });

  it('版本冲突后保留编辑内容并提示重新加载', async () => {
    vi.stubGlobal('fetch', vi.fn(async (_url, init) => init?.method === 'PATCH'
      ? Response.json({ code: 'SETTINGS_CONFLICT', message: '配置已被修改，请重新加载',
        request_id: 'offline-id' }, { status: 409 })
      : Response.json(snapshot)));
    render(<Settings token="offline-token" />);
    fireEvent.click(screen.getByRole('button', { name: 'LLM设置' }));
    fireEvent.change(await screen.findByLabelText('温度'), { target: { value: '0.4' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    expect(await screen.findByText('配置已被修改，请重新加载')).toBeInTheDocument();
    expect(screen.getByLabelText('温度')).toHaveValue(0.4);
  });
});


it.each([
  ['chat_greeting_time_range', '主动问候生效时间段'],
  ['chat_auto_speak_time_range', '自动回复生效时间段'],
])('时间段独立保存与清空：%s', async (name, label) => {
  // 只提交当前编辑时段，保留另一行为的配置；清空明确表示全天。
  const submitted: unknown[] = [];
  const fields = [
    { name: 'chat_greeting_time_range', description: '主动问候生效时间段' },
    { name: 'chat_auto_speak_time_range', description: '自动回复生效时间段' },
  ].map(field => ({ ...field, kind: 'string', value: '09:00-18:00', nullable: false,
    secret_is_set: false, restart_required: false }));
  vi.stubGlobal('fetch', vi.fn(async (_url, init) => {
    if (init?.method === 'PATCH') {
      const body = JSON.parse(init.body);
      submitted.push(body.values);
      fields.find(field => field.name === name)!.value = body.values[name];
    }
    return Response.json({ ...snapshot, fields });
  }));
  render(<Settings token="offline-token" />);
  fireEvent.click(await screen.findByRole('button', { name: '自动回复设置' }));
  fireEvent.change(screen.getByLabelText(label), { target: { value: '22:00-06:00' } });
  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  await waitFor(() => expect(submitted).toEqual([{ [name]: '22:00-06:00' }]));
  await waitFor(() => expect(screen.getByRole('button', { name: '保存修改' })).toBeDisabled());
  fireEvent.change(screen.getByLabelText(label), { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  await waitFor(() => expect(submitted).toEqual([{ [name]: '22:00-06:00' }, { [name]: '' }]));
});
