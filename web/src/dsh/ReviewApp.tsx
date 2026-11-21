import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';

const path = '/dsh/manage/v1/proposals';
const states = { pending_review: '待审查', accepted: '已接受', rejected: '已驳回' };
const outcomes = { passed: '通过', failed: '失败', unknown: '未知' };
const sources = { dsh: 'DSH', taobot_admin: '管理员', taobot_agent: '管理端 Agent' };

type Decision = 'accept' | 'reject';
type Proposal = {
  id: string;
  summary: string;
  source: keyof typeof sources;
  status: keyof typeof states;
  decision_note: string | null;
  verification: { status: keyof typeof outcomes; summary: string; tests: string | null } | null;
};

/** 凭据仅保留在当前页面内存；所有请求固定同源，禁止跟随重定向。 */
async function call<T>(token: string, suffix = '', body?: object): Promise<T> {
  const response = await fetch(path + suffix, {
    method: body ? 'POST' : 'GET',
    headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    mode: 'same-origin', redirect: 'error', cache: 'no-store',
  });
  if (response.status === 401) throw new Error('管理员密码无效。');
  if (response.status === 404) throw new Error('审查入口不可用，或提案已处置或不再保留。请刷新列表。');
  if (!response.ok) throw new Error('请求未成功。请检查 DSH 交接服务。');
  return response.json() as Promise<T>;
}

/** 独立审查入口，不加载普通工作台、QQ 或模型配置。 */
export default function ReviewApp() {
  const [password, setPassword] = useState('');
  const [token, setToken] = useState('');
  const [items, setItems] = useState<Proposal[]>([]);
  const [summary, setSummary] = useState('');
  const [choice, setChoice] = useState<{ id: string; decision: Decision } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { document.title = 'DSH 提案审查 · taobot'; }, []);

  /** 操作失败时保留当前快照；写入请求不自动重试。 */
  async function run(operation: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError('');
    try { await operation(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : '请求失败。'); }
    finally { setBusy(false); }
  }

  /** 实际访问已认证的审查接口，不能通过公开登录模式获得权限。 */
  function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!password) return;
    void run(async () => {
      const result = await call<{ items: Proposal[] }>(password);
      setItems(result.items); setToken(password); setPassword('');
    });
  }

  /** 提交只进入待审查状态；使用服务端收到的记录更新列表。 */
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!summary.trim()) return;
    void run(async () => {
      const { proposal } = await call<{ proposal: Proposal }>(token, '', { summary });
      setItems(current => [proposal, ...current].slice(0, 20)); setSummary('');
    });
  }

  /** 只有再次点击确认才写入人工处置，不请求执行器。 */
  async function decide(id: string, decision: Decision) {
    const { proposal } = await call<{ proposal: Proposal }>(token, `/${encodeURIComponent(id)}/decision`, { decision });
    setItems(current => current.map(item => item.id === id ? proposal : item)); setChoice(null);
  }

  return <main className="independent-agent" aria-busy={busy}>
    <h1>DSH 提案审查</h1>
    <p>接受提案只登记人工决定，不会启动 DSH、修改代码或运行测试。</p>
    {error && <p role="alert">{error}</p>}
    {!token ? <form onSubmit={login}>
      <label htmlFor="dsh-review-password">taobot 管理员密码</label>{' '}
      <input id="dsh-review-password" type="password" value={password} autoComplete="off"
        disabled={busy} onChange={event => setPassword(event.target.value)} />{' '}
      <button disabled={busy || !password}>登录审查</button>
    </form> : <>
      <button type="button" disabled={busy} onClick={() => void run(async () => {
        setItems((await call<{ items: Proposal[] }>(token)).items); setChoice(null);
      })}>刷新提案</button>{' '}
      <button type="button" disabled={busy} onClick={() => {
        setToken(''); setItems([]); setSummary(''); setChoice(null); setError('');
      }}>退出审查</button>
      <form onSubmit={submit}>
        <label htmlFor="dsh-review-summary">改进建议（不要包含凭据或聊天原文）</label>{' '}
        <textarea id="dsh-review-summary" maxLength={500} value={summary} disabled={busy}
          onChange={event => setSummary(event.target.value)} />{' '}
        <button disabled={busy || !summary.trim()}>提交待审查提案</button>
      </form>
      <h2>最近提案</h2>
      {!items.length && <p>暂无提案。</p>}
      {items.map(item => <article key={item.id} style={{ overflowWrap: 'anywhere' }}>
        <h3>{states[item.status]} · {sources[item.source]}</h3>
        <p>编号：<code>{item.id}</code></p>
        <p>{item.summary}</p>
        {item.decision_note && <p>审查备注：{item.decision_note}</p>}
        {item.verification && <section aria-label="DSH 自报结果">
          <p>DSH 自报：{outcomes[item.verification.status]}（未独立验证）</p>
          <p>{item.verification.summary}</p>
          {item.verification.tests && <p>测试说明：{item.verification.tests}</p>}
        </section>}
        {item.status === 'pending_review' && (choice?.id === item.id ? <>
          <button type="button" disabled={busy} onClick={() => void run(() => decide(item.id, choice.decision))}>
            {choice.decision === 'accept' ? '确认接受提案' : '确认驳回提案'}
          </button>{' '}
          <button type="button" disabled={busy} onClick={() => setChoice(null)}>取消</button>
        </> : <>
          <button type="button" disabled={busy} onClick={() => setChoice({ id: item.id, decision: 'accept' })}>接受提案</button>{' '}
          <button type="button" disabled={busy} onClick={() => setChoice({ id: item.id, decision: 'reject' })}>驳回提案</button>
        </>)}
      </article>)}
    </>}
  </main>;
}
