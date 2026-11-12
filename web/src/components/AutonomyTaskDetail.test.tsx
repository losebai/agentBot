import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { AutonomousTask } from '../autonomy-api';
import { AutonomyResult, AutonomyTaskDetail, ReadableRecord } from './AutonomyTaskDetail';

const task: AutonomousTask = {
  id: 'cycle', revision: 1, kind: 'self_cycle', goal: '观察近期事件和待办',
  status: 'succeeded', cursor: 1, attempts: 0, error_code: null,
  created_at: '2026-11-12T01:00:00Z', completed_at: '2026-11-12T01:00:03Z',
  steps: [{ action: 'reflect', text: '', tags: [] }],
  outputs: [{ reflection: '部署版本已核对，暂缺地址。', reason: '已有补齐地址的排期任务。',
    decision: 'create_task', intent: '核对部署地址', uncertainties: ['最终地址尚未确认'] }],
  reflection_result: { outcome: 'intent_disabled', task_id: null, next_wake_at: '2026-11-12T02:00:03Z' },
  reflection_setup: { identity: { name: '阿澄', role: '整理资料的助手', style: '简洁', relationships: '', boundaries: '只观察不执行命令' },
    agent_role: '帮助用户核对部署材料', agent_personality: '耐心严谨', habits: '先给结论，再列依据' },
  reflection_context: { observed_at: '2026-11-12T01:00:01Z',
    state: { latest_reflection: '上轮等待版本信息', reflection_focus: '核对版本', next_intent: '等待补充资料', recent_errors: [] },
    experience_sources: [{ task_id: 'learning-source', goal: '检查发布说明', status: 'succeeded', evidence: '已整理发布记录',
      attempted_steps: [{ action: 'draft', text: '按版本逐项比对' }] }],
    recent_events: [{ id: 'event', text: '本周先核对版本', source: 'self_report', occurred_at: '2026-11-11T01:00:00Z' }],
    recent_memory: [{ id: 12, content: '上线前必须核对版本', kind: 'fact', topic: '部署', tags: [] }],
    conversation: [{ role: 'user', content: '地址明天提供' }],
    open_intents: [{ id: 'pending', goal: '明日补齐地址', status: 'pending', cursor: 0, steps: 1, error_code: null }],
    recent_results: [{ task_id: 'done', goal: '整理部署版本', status: 'succeeded', evidence: '版本已核对' }],
  },
};

it('扩展结果和审计以可读内容展示，不能退回原始JSON', () => {
  const { container } = render(<>
    <AutonomyResult value={{ proposal_count: 2, approved: false }} />
    <ReadableRecord value={{ reflection: { reflection: '证据不足', decision: 'sleep' },
      intent_created: false, result: { task_id: null } }} />
  </>);
  expect(screen.getByText('提案数量')).toBeVisible();
  expect(screen.getByText('证据不足')).toBeVisible();
  expect(screen.getByText('暂不行动')).toBeVisible();
  expect(container.querySelector('pre')).toBeNull();
  expect(container.textContent).not.toContain('proposal_count');
  expect(container.textContent).not.toContain('intent_created');
});

it('详情展示本轮证据、结论和实际结果，不把建议当作已执行', () => {
  render(<AutonomyTaskDetail task={task} />);
  for (const name of ['本轮结论', '判断依据', '实际结果', '下一步', '本轮上下文（观察依据）']) {
    expect(screen.getByRole('heading', { name })).toBeVisible();
  }
  expect(screen.getByText('部署版本已核对，暂缺地址。')).toBeVisible();
  expect(screen.getByText('已有补齐地址的排期任务。')).toBeVisible();
  expect(screen.getByText('仅保留建议：宿主未开启意图发现，没有创建后续任务。')).toBeVisible();
  expect(screen.getByText('本周先核对版本')).toBeVisible();
  expect(screen.getByText('上线前必须核对版本')).toBeVisible();
  expect(screen.getByText('用户：地址明天提供')).toBeVisible();
  expect(screen.getByText(/明日补齐地址 · 待执行/)).toBeVisible();
  expect(screen.getByText('版本已核对')).toBeVisible();
  for (const content of ['整理资料的助手', '只观察不执行命令', '帮助用户核对部署材料', '耐心严谨',
    '先给结论，再列依据', '上轮等待版本信息', '等待补充资料', '已整理发布记录', '文字整理：按版本逐项比对']) {
    expect(screen.getByText(content)).toBeVisible();
  }
  expect(screen.queryByText(/原始记录|JSON|调试/)).toBeNull();
});

it('旧记录没有上下文和执行回执时明确缺失，不把完成状态当成任务已创建', () => {
  render(<AutonomyTaskDetail task={{ ...task, reflection_context: undefined, reflection_setup: undefined, reflection_result: undefined }} />);
  expect(screen.getByText('此历史记录未保存本轮上下文，不能还原当时看过的资料。')).toBeVisible();
  expect(screen.getByText('此历史记录未保存当时的角色与习惯，不使用当前设定补填。')).toBeVisible();
  expect(screen.getByText('历史记录未保存执行回执，无法确认是否创建了后续任务。')).toBeVisible();
});

it('失败的反思保留观察依据但不宣称已有结论', () => {
  render(<AutonomyTaskDetail task={{ ...task, status: 'failed', outputs: [], cursor: 0,
    error_code: 'OFFLINE_MODEL_FAILED', reflection_result: undefined }} />);
  expect(screen.getByText('本轮尚未形成结论。')).toBeVisible();
  expect(screen.getByText('OFFLINE_MODEL_FAILED')).toBeVisible();
  expect(screen.getByText('本周先核对版本')).toBeVisible();
});

it('等待用户显示具体问题，并明确问题尚未发送', () => {
  render(<AutonomyTaskDetail task={{ ...task, outputs: [{ reflection: '需要补齐地址。',
    decision: 'ask_user', question: '请提供部署地址。' }], reflection_result: {
    outcome: 'awaiting_user', task_id: null, next_wake_at: '2026-11-12T02:00:03Z',
  } }} />);
  expect(screen.getByText('待用户确认：请提供部署地址。')).toBeVisible();
  expect(screen.getByText('已记录待确认问题，尚未向用户发送，也未创建后续任务。')).toBeVisible();
});
