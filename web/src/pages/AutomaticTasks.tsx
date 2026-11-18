import { Alert, Button, Descriptions, Empty, Input, Modal, Popconfirm, Select, Space, Switch, Table, Tabs, Tag, Tooltip } from 'antd';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiClient, errorMessage } from '../api';
import { AutonomyApi } from '../autonomy-api';
import type { AutonomousTask, Profile } from '../autonomy-api';
import { JobsApi } from '../jobs-api';
import type { JobDetail, ScheduledJob } from '../jobs-api';
import { RecordPagination } from '../components/RecordPagination';

const labels: Record<string, string> = { PENDING: '待执行', RUNNING: '执行中', SUCCEEDED: '成功', FAILED: '失败', CANCELLED: '已取消',
  pending: '待执行', running: '执行中', succeeded: '成功', failed: '失败', cancelled: '已取消', retry: '等待重试', blocked: '策略等待', approval: '待审批' };
/** 日期明确按北京时间显示，不依赖浏览器或后端操作系统时区。 */
function stamp(value: string | null | undefined) {
  if (!value) return '—';
  return new Date(value.endsWith('Z') || /[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z').toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });
}

/** 重复规则只描述执行频率，启停状态另行显示以免与执行结果混淆。 */
function recurrence(seconds: number | null | undefined) {
  if (!seconds) return '一次性';
  const interval = seconds % 86400 === 0 ? `${seconds / 86400} 天`
    : seconds % 3600 === 0 ? `${seconds / 3600} 小时`
      : seconds % 60 === 0 ? `${seconds / 60} 分钟` : `${seconds} 秒`;
  return `每 ${interval}`;
}

/** 周期启停由持久化开关决定；一次性任务只按本次执行阶段显示。 */
function jobActivity(seconds: number | null | undefined, enabled: boolean | undefined, status: string) {
  if (seconds != null) return <Tag color={enabled ? 'green' : 'red'}>{enabled ? '已启动' : '已停止'}</Tag>;
  if (status === 'PENDING') return <Tag color="blue">待执行</Tag>;
  if (status === 'RUNNING') return <Tag color="processing">执行中</Tag>;
  return <Tag>已结束</Tag>;
}

/** 统一后台观察入口；独立宿主只显示本地计划任务，不加载 QQ 定时任务。 */
export function AutomaticTasks({ token, localOnly = false }: { token: string; localOnly?: boolean }) {
  const api = useMemo(() => new JobsApi(token), [token]);
  const autonomy = useMemo(() => new AutonomyApi(token), [token]);
  const base = useMemo(() => new ApiClient(token), [token]);
  const [tab, setTab] = useState(localOnly ? 'autonomy' : 'jobs');
  const [jobs, setJobs] = useState<ScheduledJob[]>([]), [total, setTotal] = useState(0);
  const [profiles, setProfiles] = useState<Profile[]>([]), [selected, setSelected] = useState('');
  const [tasks, setTasks] = useState<AutonomousTask[]>([]), [hasMore, setHasMore] = useState(false);
  const [taskPages, setTaskPages] = useState(1);
  // 两类任务列表首次打开均按每页 10 条显示，Job 请求与分页控件共用该条数。
  const [status, setStatus] = useState(''), [page, setPage] = useState(1), [size, setSize] = useState(10);
  const [paused, setPaused] = useState(false), [busy, setBusy] = useState(false), [loading, setLoading] = useState(true);
  const [error, setError] = useState(''), [detail, setDetail] = useState<JobDetail | AutonomousTask>();
  const [goal, setGoal] = useState(''), [runAt, setRunAt] = useState('');
  const pending = useRef<AbortController>(), reading = useRef<AbortController>();
  const alive = useRef(true);
  const profile = profiles.find(item => item.id === selected);

  /** 每次切换条件取消旧查询，自动刷新仅执行只读接口。 */
  const load = useCallback(async () => {
    pending.current?.abort(); const controller = new AbortController(); pending.current = controller;
    setLoading(true); setError('');
    try {
      const settings = await base.settings(controller.signal);
      const people: Profile[] = []; let after = '';
      do { const rows = await autonomy.profiles(after, controller.signal); people.push(...rows); after = rows.length === 50 ? rows[rows.length - 1].id : ''; } while (after && !controller.signal.aborted);
      if (controller.signal.aborted) return;
      setProfiles(people); setPaused(settings.fields.find(field => field.name === 'chat_active_actions_paused')?.value === true);
      if (selected && !people.some(item => item.id === selected)) { setSelected(people[0]?.id || ''); setTaskPages(1); setTasks([]); return; }
      if (!selected && people.length) setSelected(people[0].id);
      if (tab === 'jobs') {
        const result = await api.jobs(page, size, status, controller.signal);
        if (!controller.signal.aborted) { setJobs(result.items); setTotal(result.total); }
      } else if (selected) {
        // 刷新保留已加载的历史范围，逐页读取以遵守任务接口的游标顺序。
        const all: AutonomousTask[] = []; let cursor = ''; let more = false;
        for (let index = 0; index < taskPages; index++) {
          const rows = await autonomy.tasks(selected, cursor, controller.signal);
          if (controller.signal.aborted) return;
          all.push(...rows); more = rows.length === 50;
          if (!more) break;
          cursor = rows[rows.length - 1].id;
        }
        setTasks(all); setHasMore(more);
      } else { setTasks([]); setHasMore(false); }
    } catch (failure) { if (!controller.signal.aborted) setError(errorMessage(failure)); }
    finally { if (!controller.signal.aborted) setLoading(false); }
  }, [api, autonomy, base, page, selected, size, status, tab, taskPages]);
  const latestLoad = useRef(load);
  latestLoad.current = load;
  // 写入可能跨越身份切换；完成后刷新当前视图，卸载后不再修改页面状态。
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { setDetail(undefined); void load(); return () => { pending.current?.abort(); reading.current?.abort(); }; }, [load]);
  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden && !busy && !loading) void load(); }, 10000);
    return () => window.clearInterval(timer);
  }, [busy, loading, load]);
  /** 写操作成功后刷新；冲突或失败保持错误可见，不自动重试副作用。 */
  async function operate(action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true); setError('');
    try { await action(); if (alive.current) await latestLoad.current(); }
    catch (failure) { if (alive.current) setError(errorMessage(failure)); }
    finally { if (alive.current) setBusy(false); }
  }
  /** 投递与执行分开查验，切换或离开时取消详情读取。 */
  async function inspect(job: ScheduledJob) {
    reading.current?.abort(); const controller = new AbortController(); reading.current = controller;
    try { const result = await api.detail(job.id, controller.signal); if (!controller.signal.aborted) setDetail(result); }
    catch (failure) { if (!controller.signal.aborted) setError(errorMessage(failure)); }
  }
  /** 宿主暂停只提交当前开关，恢复仍需要身份启用且相应 worker 已运行。 */
  async function togglePause() {
    await operate(async () => { const current = await base.settings(); await base.updateSettings(current.database_revision, { chat_active_actions_paused: !paused }); });
  }
  return <div className="page-content">
    <div className="page-heading"><h1>自动任务</h1><Space><Button onClick={() => void load()} loading={loading}>刷新任务</Button><Switch checked={paused} disabled={busy || loading} onChange={() => void togglePause()} aria-label="主动行动总暂停" /><span>主动行动总暂停</span></Space></div>
    <Alert type="info" showIcon message="后台按计划执行；页面每10秒只读刷新，关闭页面不会停止 worker。" description="总暂停会阻止后续后台行动；已开始的调用可能完成，取消不能撤回已发生的工具副作用或消息。当前不能从网页启动进程。" />
    {error && <Alert type="error" showIcon message={error} />}
    <Tabs activeKey={tab} onChange={setTab} items={[
      ...(!localOnly ? [{ key: 'jobs', label: 'Job 定时调用', children: <>
        <p>查看一次性与周期定时调用。周期在成功投递后安排下一次，错过的时间点跳过；执行失败停止周期并保留记录。</p>
        <Select aria-label="任务状态" value={status} style={{ width: 180 }} onChange={value => { setStatus(value); setPage(1); }} options={[{ value: '', label: '全部状态' }, ...['PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED'].map(value => ({ value, label: labels[value] }))]} />
        <Table rowKey="id" loading={loading} dataSource={jobs} pagination={false} scroll={{ x: 1000 }} columns={[
          { title: '任务', render: (_, row) => <><div><Tooltip title={row.prompt}>
            {/* 按 Unicode 字符截取，悬浮提示保留完整正文。 */}
            <span>{Array.from(row.prompt).slice(0, 10).join('')}</span>
          </Tooltip></div><small>{row.id}</small></> },
          { title: 'Agent / 模型', render: (_, row) => row.agent_code || row.model },
          { title: '重复规则', render: (_, row) => <><div>{recurrence(row.repeat_interval_seconds)}</div><small>{row.schedule_id || '—'}</small></> },
          { title: '启停状态', render: (_, row) => jobActivity(row.repeat_interval_seconds, row.repeat_enabled, row.status) },
          { title: '执行历史', render: (_, row) => `${row.execution_count ?? 0} 次${row.pending_count ? ` · 待执行 ${row.pending_count}` : ''}` },
          { title: '提醒对象', render: (_, row) => row.mention_target_id ? `@${row.mention_target_id}` : '不附加 @' },
          { title: '执行状态', render: (_, row) => <><Tag>{labels[row.status]}</Tag><div>{row.error_code}</div></> },
          { title: '计划时间（北京）', render: (_, row) => stamp(row.run_at) },
          { title: '投递', render: (_, row) => row.delivered_at ? stamp(row.delivered_at) : row.status === 'SUCCEEDED' ? '待投递' : '—' },
          { title: '操作', render: (_, row) => <Space><Button onClick={() => void inspect(row)}>详情</Button>{(['PENDING', 'RUNNING'].includes(row.status) || row.repeat_enabled) && <Popconfirm title={row.repeat_enabled ? '停止整个周期？已开始投递的消息可能完成。' : '取消此任务？已发生的操作无法撤回。'} onConfirm={() => operate(() => api.cancel(row))}><Button danger disabled={busy}>{row.repeat_enabled ? '停止周期' : '取消任务'}</Button></Popconfirm>}</Space> },
        ]} />
        <RecordPagination current={page} pageSize={size} total={total} loading={loading} hasNext={page * size < total} onChange={(number, count) => { setPage(number); setSize(count); }} />
      </> }] : []),
      { key: 'autonomy', label: '持续智能体计划', children: <>
        <Space wrap><Select aria-label="任务所属身份" style={{ minWidth: 220 }} value={selected || undefined} placeholder="选择身份" onChange={value => { setSelected(value); setTaskPages(1); setTasks([]); }} options={profiles.map(item => ({ value: item.id, label: item.identity.name }))} />
          {profile && <><Tag>{profile.policy.paused ? '身份暂停' : '身份启用'}</Tag><Button disabled={busy} onClick={() => void operate(() => profile.policy.paused ? autonomy.update(profile, { policy: { ...profile.policy, paused: false } }) : autonomy.pause(profile.id))}>{profile.policy.paused ? '恢复身份' : '暂停身份'}</Button></>}</Space>
        {profile ? <>
          <p>目标保存后由 worker 规划和执行，重启后按检查点恢复。暂停会保留全部待办。</p>
          <Space wrap><Input aria-label="自动任务目标" placeholder="输入需要后台完成的目标" maxLength={4000} value={goal} onChange={event => setGoal(event.target.value)} />
            <Input title="北京时间，留空立即执行" aria-label="自动任务执行时间（北京时间）" type="datetime-local" value={runAt} onChange={event => setRunAt(event.target.value)} />
            <Button type="primary" disabled={busy || !goal.trim()} onClick={() => void operate(async () => { await autonomy.createTask(profile.id, goal.trim(), runAt ? new Date(runAt + '+08:00').toISOString() : null); setGoal(''); setRunAt(''); })}>新建目标</Button></Space>
          <Table rowKey="id" loading={loading} dataSource={tasks} pagination={{ pageSize: 10 }} scroll={{ x: 800 }} columns={[
            { title: '目标', dataIndex: 'goal' }, { title: '状态', render: (_, row) => <><Tag>{labels[row.status] || row.status}</Tag><div>{row.error_code}</div></> },
            { title: '进度', render: (_, row) => `${row.cursor} / ${row.steps.length}` },
            { title: '下次检查（北京）', render: (_, row) => stamp(row.next_run_at) },
            { title: '操作', render: (_, row) => <Space><Button onClick={() => setDetail(row)}>详情</Button>
              {(row.status === 'approval' || (row.status === 'blocked' && ['AGENT_BINDING_CHANGED', 'AGENT_BINDING_STALE'].includes(row.error_code || ''))) && <Button disabled={busy} onClick={() => void operate(() => autonomy.decideTask(profile.id, row, true))}>批准计划</Button>}
              {!['succeeded', 'failed', 'cancelled'].includes(row.status) && <Popconfirm title="取消此计划？" onConfirm={() => operate(() => autonomy.decideTask(profile.id, row, false))}><Button danger disabled={busy}>取消计划</Button></Popconfirm>}
            </Space> },
          ]} />{hasMore && <Button disabled={busy || loading} onClick={() => setTaskPages(value => value + 1)}>加载更早任务</Button>}
        </> : <Empty description="暂无持续身份，请先在持续智能体中创建。" />}
      </> },
    ]} />
    <Modal title="任务详情与执行记录" open={!!detail} footer={null} width={800} onCancel={() => setDetail(undefined)}>
      {detail && ('job' in detail ? <>
        <Descriptions column={1} items={[{ key: 'prompt', label: '任务正文', children: detail.job.prompt }, { key: 'recurrence', label: '重复规则', children: recurrence(detail.job.repeatIntervalSeconds) }, { key: 'activity', label: '启停状态', children: jobActivity(detail.job.repeatIntervalSeconds, detail.job.repeatEnabled, detail.job.status) }, { key: 'mention', label: '提醒对象', children: detail.job.mentionTargetId ? `@${detail.job.mentionTargetId}` : '不附加 @' }, { key: 'next', label: '下次计划（北京）', children: stamp(detail.next_run_at) }]} />
        <h3>执行历史（{detail.history?.length ?? 0}）</h3>
        {detail.history?.length ? <Table rowKey="id" pagination={false} dataSource={detail.history} scroll={{ x: 900 }} columns={[
          { title: '状态', render: (_, row) => labels[row.status] || row.status },
          { title: '计划时间（北京）', render: (_, row) => stamp(row.run_at) },
          { title: '结果', render: (_, row) => <span style={{ whiteSpace: 'pre-wrap' }}>{row.result || '—'}</span> },
          { title: '投递', render: (_, row) => stamp(row.delivered_at) },
          { title: '错误', dataIndex: 'error_code' },
        ]} /> : <p>尚无执行历史。</p>}
        <h3>重试与中断记录</h3>
        <Table rowKey={(row, index) => `${row.job_id}-${index}`} pagination={false} dataSource={detail.attempts} columns={[{ title: '状态', dataIndex: 'status' }, { title: '开始（北京）', render: (_, row) => stamp(row.started_at) }, { title: '结束（北京）', render: (_, row) => stamp(row.completed_at) }, { title: '错误', dataIndex: 'error_code' }]} />
      </> : <>
        <Descriptions column={1} items={[
          { key: 'goal', label: '任务目标', children: detail.goal },
          { key: 'status', label: '当前状态', children: labels[detail.status] || detail.status },
          { key: 'progress', label: '执行进度', children: `${detail.cursor} / ${detail.steps.length}` },
          { key: 'attempts', label: '尝试次数', children: detail.attempts },
          { key: 'next', label: '下次检查（北京）', children: stamp(detail.next_run_at) },
          { key: 'error', label: '最近错误', children: detail.error_code || '无' },
        ]} />
        <h3>执行步骤</h3>
        {detail.steps.length ? <ol>{detail.steps.map((step, index) => <li key={index}>
          <Tag>{index < detail.cursor ? '已完成' : '待执行'}</Tag><strong>{step.action}</strong> {step.text}
        </li>)}</ol> : <p>尚未生成计划。</p>}
        <h3>执行结果</h3>
        <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{detail.outputs.length ? JSON.stringify(detail.outputs, null, 2) : '尚无结果'}</pre>
      </>)}
    </Modal>
  </div>;
}
