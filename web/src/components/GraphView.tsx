/** Workflows of a project: start one, watch it as a graph, decide at its gates, and take over its results. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Check, ChevronDown, FolderGit2, GitCommitHorizontal, GitMerge, MessageSquare, Play, Plus, RotateCcw, ShieldAlert, ShieldCheck, Square, Trash2, X } from 'lucide-react'
import {
  api, ApiError, type AppConfig, type Executor, type GateId, type InboxApproval, type WorkflowPermissions, type Evaluation, type FileDiff, type GraphNode, type Mode, type Target, type Trial, type VerifyContractResponse, type WorkflowKind, type WorkflowPreset,
  type Restored, type WorkflowRun, type WorkflowStep, type WorkflowTurn, type WorkflowCommit, type Worktree, type WorktreeResult,
} from '../api'
import { journalDraft, journalResult, linkJournal } from '../journal'
import type { Shell } from '../shell'
import { askToNotify } from '../notify'
import { COMMENT_LIMIT, compose, placeOf, useDraft, type Notes } from '../diffNotes'
import DiffView from './DiffView'
import { startTarget, usable } from './ExecutorPicker'
import ApprovalCard from './ApprovalCard'
import GraphPermissions, { permissionSummary } from './GraphPermissions'
import { FolderChanges, modelName, NodeOutput, Now } from './GraphOutput'
import { OUTPUT_EVENTS, useWorkflowOutput } from '../workflowOutput'
import GraphCanvas, { NODE_STATE, type NodeState } from './GraphCanvas'
import { costText, Markdown } from './MessageView'

/** Which step asks; parallel work is named, since several may ask at the same time */
function askedBy(run: WorkflowRun, ask: InboxApproval, label = 'エージェント') {
  const tasks = run.config?.tasks
  const text = ask.task && Array.isArray(tasks) ? String(tasks[ask.task - 1] ?? '').split('\n')[0].slice(0, 40) : ''
  return text ? `「${ask.task}. ${text}」` : label
}

const STATUS: Record<WorkflowRun['status'], { text: string; tone: string }> = {
  pending: { text: '待機中', tone: 'text-muted' }, running: { text: '実行中', tone: 'text-accent' }, waiting_approval: { text: '判断待ち', tone: 'text-warn' },
  paused: { text: '一時停止', tone: 'text-warn' }, interrupted: { text: '中断', tone: 'text-warn' }, complete: { text: '完了', tone: 'text-ok' },
  failed: { text: '失敗', tone: 'text-danger' }, cancelled: { text: '停止済み', tone: 'text-muted' },
}
const LIST = 232
const CHOSEN = 'omni.graph.permissions'

/** The last choice in this browser, within today's limit. */
function startPermissions(config: AppConfig | null): WorkflowPermissions {
  let saved: Partial<WorkflowPermissions> = {}
  try { saved = JSON.parse(localStorage.getItem(CHOSEN) ?? '{}') ?? {} } catch { /* damaged or disabled */ }
  const levels = ['ask', 'auto_edit', 'auto'] as const
  const level = Math.max(0, levels.indexOf(saved.approval_mode ?? config?.approval_default ?? 'auto_edit'))
  return { approval_mode: levels[Math.min(level, levels.indexOf(config?.approval_max ?? 'auto'))],
    auto_approve: Array.isArray(saved.auto_approve) ? saved.auto_approve.filter((id): id is GateId => id === 'plan_gate' || id === 'finish_gate') : [], allow_rules: [] }
}
const permissionsOf = (run: WorkflowRun, config: AppConfig | null): WorkflowPermissions => ({
  approval_mode: (run.config.approval_mode as WorkflowPermissions['approval_mode'] | null) ?? config?.approval_default ?? 'auto_edit', auto_approve: (run.config.auto_approve as GateId[] | undefined) ?? [],
  allow_rules: (run.config.allow_rules as WorkflowPermissions['allow_rules'] | undefined) ?? [],
})
const message = (error: unknown, fallback: string) => error instanceof TypeError ? `${fallback}（通信できません）` : error instanceof Error ? error.message : fallback
const working = (run: WorkflowRun) => run.status === 'running' || run.status === 'pending'
const field = 'w-full rounded-lg border border-border bg-bg px-2.5 py-2 text-sm outline-none focus:border-accent'

export default function GraphView({ project, runId, width, visible, shell, tabId, onRun }: {
  project: string; runId: string | null; width: number; visible: boolean; shell: Shell; tabId: string
  onRun: (id: string | null, replace?: boolean) => void
}) {
  const [presets, setPresets] = useState<WorkflowPreset[]>([])
  const [runs, setRuns] = useState<WorkflowRun[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const put = useCallback((run: WorkflowRun) => setRuns((list) => {
    if (!list) return [run]
    return list.some((item) => item.id === run.id) ? list.map((item) => item.id === run.id ? run : item) : [run, ...list]
  }), [])

  useEffect(() => { api.workflowPresets().then((data) => setPresets(data.presets)).catch((caught) => setError(message(caught, '読み込めませんでした'))) }, [])
  // Runs change by themselves and from other screens: read them again when this view is looked at or a gate opens
  useEffect(() => {
    if (!visible) return
    let current = true
    api.workflows(project).then((data) => { if (current) { setRuns(data.workflows); setError(null) } })
      .catch((caught) => { if (current) setError(message(caught, 'グラフの一覧を読み込めませんでした')) })
    return () => { current = false }
  }, [project, visible, shell.approvals])

  // An older run is not in the list
  const listed = runs?.find((run) => run.id === runId)
  const missing = !!runId && !!runs && !listed
  useEffect(() => {
    if (!missing) return
    let current = true
    api.workflow(runId!).then((run) => { if (current && run.project === project) put(run); else if (current) onRun(null, true) }).catch((caught) => {
      if (!current) return
      if (caught instanceof ApiError && caught.status === 404) onRun(null, true)
      setError(message(caught, 'グラフを読み込めませんでした'))
    })
    return () => { current = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [missing, runId])

  async function remove(targets: WorkflowRun[]) {
    const what = targets.length === 1 ? `「${targets[0].title}」` : `終わった ${targets.length} 件`
    if (!window.confirm(`${what}の履歴と作業の記録を削除します。元に戻せません。変更されたファイルと作業コピーは残りますが、前の状態には戻せなくなります。`)) return
    setError(null)
    for (const target of targets) {
      try { await api.deleteWorkflow(target.id) } catch (caught) {
        if (!(caught instanceof ApiError && caught.status === 404)) { setError(message(caught, '削除できませんでした')); break }
      }
      setRuns((all) => all?.filter((item) => item.id !== target.id) ?? null)
      if (target.id === runId) onRun(null, true)
    }
    shell.refreshInbox()
  }
  const over = (runs ?? []).filter((run) => run.status === 'complete' || run.status === 'failed' || run.status === 'cancelled')

  const beside = width >= 860
  const list = <><RunList runs={runs ?? []} presets={presets} approvals={shell.approvals} selected={runId} onSelect={onRun} />
    {over.length > 1 && <button onClick={() => void remove(over)} className="mt-2 flex w-full items-center gap-1.5 rounded-lg px-2.5 py-2 text-xs text-muted hover:text-danger"><Trash2 className="size-3.5" aria-hidden />終わった {over.length} 件を削除</button>}</>
  const room = width - (beside ? LIST : 0) - 32
  return <div className="flex min-h-0 flex-1">
    {beside && <aside aria-label="これまでの実行" style={{ width: LIST }} className="scroll-stable shrink-0 overflow-y-auto border-r border-border p-2">
      <button onClick={() => onRun(null)} aria-current={!runId ? 'page' : undefined}
        className={`mb-2 flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-sm ${!runId ? 'bg-raised font-medium' : 'hover:bg-raised/60'}`}><Plus className="size-4" aria-hidden />新しく始める</button>
      {list}
    </aside>}
    <div className="scroll-stable min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-4xl p-4 pb-16">
        {error && <p role="alert" className="mb-3 rounded-lg border border-danger/40 bg-danger/10 p-2.5 text-sm text-danger">{error}</p>}
        {runId ? <>
          {!beside && <button onClick={() => onRun(null)} className="mb-3 flex items-center gap-1 text-sm text-muted hover:text-fg"><ArrowLeft className="size-4" aria-hidden />一覧・新しく始める</button>}
          {listed ? <Run key={listed.id} run={listed} preset={presets.find((item) => item.kind === listed.kind)} width={Math.min(room, 864)} visible={visible} shell={shell} tabId={tabId} onChange={put} onDelete={() => void remove([listed])} />
            : <p className="text-sm text-muted">読み込み中…</p>}
        </> : <>
          <NewRun project={project} presets={presets} width={Math.min(room, 864)} shell={shell} onStarted={(run) => { linkJournal(project, run.id); put(run); onRun(run.id) }} />
          {!beside && !!runs?.length && <section className="mt-8"><h3 className="mb-2 text-sm font-medium text-muted">これまでの実行</h3>{list}</section>}
          <Copies project={project} shell={shell} tabId={tabId} visible={visible} />
        </>}
      </div>
    </div>
  </div>
}

function RunList({ runs, presets, approvals, selected, onSelect }: { runs: WorkflowRun[]; presets: WorkflowPreset[]; approvals: InboxApproval[]; selected: string | null; onSelect: (id: string) => void }) {
  const state = (run: WorkflowRun) => STATUS[working(run) && approvals.some((item) => item.workflow_id === run.id) ? 'waiting_approval' : run.status]
  const step = (run: WorkflowRun) => working(run) ? presets.find((item) => item.kind === run.kind)?.graph.nodes.find((node) => node.id === run.current_node)?.label : null
  return <ul className="space-y-0.5">{runs.map((run) => <li key={run.id}>
    <button onClick={() => onSelect(run.id)} aria-current={run.id === selected ? 'page' : undefined} title={run.title}
      className={`w-full rounded-lg px-2.5 py-2 text-left ${run.id === selected ? 'bg-raised' : 'hover:bg-raised/60'}`}>
      <span className="block truncate text-sm">{run.title}</span>
      <span className="flex justify-between text-xs"><span className={`truncate ${state(run).tone}`}>{state(run).text}{step(run) && ` · ${step(run)}`}</span>
        <time className="shrink-0 pl-2 text-muted">{new Date(run.created_at).toLocaleString('ja-JP', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</time></span>
    </button></li>)}
  </ul>
}

// --- Starting one ----------------------------------------------------------------------------------------------------

type Choice = { key: string; label: string; target: Target; executor: Executor }

/** Every model that can work in this mode, each executor's default first. */
function choices(executors: Executor[], mode: Mode): Choice[] {
  return executors.filter((executor) => usable(executor, mode)).flatMap((executor) => {
    const first = startTarget(executor)
    return [...executor.models].sort((a, b) => Number(b.id === first.model) - Number(a.id === first.model)).map((model) => ({
      key: `${executor.id}::${model.id}`, label: executor.kind === 'router' ? `${executor.label}（${model.name}）` : `${executor.label} / ${model.name}`, executor,
      target: { provider: executor.id, model: model.id, effort: model.id === first.model ? first.effort : null },
    }))
  })
}

function NewRun({ project, presets, width, shell, onStarted }: {
  project: string; presets: WorkflowPreset[]; width: number; shell: Shell; onStarted: (run: WorkflowRun) => void
}) {
  const [kind, setKind] = useState<WorkflowKind>('plan-code-review')
  const [goal, setGoal] = useState(() => journalDraft(project)?.title ?? '')
  const [tasks, setTasks] = useState(['', ''])
  const [coder, setCoder] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [planner, setPlanner] = useState('')
  const [verifier, setVerifier] = useState<string | null>(null)
  const [command, setCommand] = useState('')
  const [contract, setContract] = useState<VerifyContractResponse | null>(null)
  const [attempts, setAttempts] = useState(3)
  const [rubric, setRubric] = useState('')
  const [parts, setParts] = useState(false)
  const [picked, setPicked] = useState<WorkflowPermissions | null>(null)
  const permissions = picked ?? startPermissions(shell.config)
  const [copy, setCopy] = useState(false)
  const [commit, setCommit] = useState(true)
  const [canCopy, setCanCopy] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const coders = useMemo(() => choices(shell.executors, 'code'), [shell.executors])
  const reviewers = useMemo(() => choices(shell.executors, 'chat'), [shell.executors])

  useEffect(() => {
    let current = true
    api.verifyContract(project).then((data) => {
      if (!current) return
      setContract(data)
      setCommand((value) => value || data.contract?.command || data.suggested?.command || '')
      setRubric((value) => value || data.contract?.rubric_path || '')
    }).catch((caught) => { if (current) setError(message(caught, '検証コマンドを読み込めませんでした')) })
    // A copy needs Git, a first commit and permission to make folders
    Promise.all([api.worktrees(project), api.branches(project)]).then(([copies, refs]) => { if (current) setCanCopy(copies.can_create && !!refs.head) })
      .catch(() => { if (current) setCanCopy(false) })
    return () => { current = false }
  }, [project])

  const preset = presets.find((item) => item.kind === kind)
  const gates = preset?.graph.nodes.filter((node) => node.role === 'human') ?? []
  // Research only reads, so any model that can chat will do
  const workers = kind === 'research' ? reviewers : coders
  const coderChoice = workers.find((item) => item.key === coder) ?? workers[0]
  // A review by another model finds more
  const automatic = coderChoice?.executor.kind === 'router'  // it keeps the checks to other models than the author by itself
  const reviewerChoice = reviewers.find((item) => item.key === reviewer) ?? (automatic ? reviewers.find((item) => item.key === coderChoice.key) : undefined) ?? reviewers.find((item) => item.executor.id !== coderChoice?.executor.id) ?? reviewers[0]
  // It runs commands, so it takes a model that can work in Code; another one than the author's looks with fresh eyes
  const canTry = !!preset?.supports_evaluator && !!shell.config?.allow_shell
  const verifierChoice = !canTry || verifier === '' ? undefined
    : coders.find((item) => item.key === verifier) ?? (automatic ? coderChoice : undefined) ?? coders.find((item) => item.executor.id !== coderChoice?.executor.id) ?? coderChoice
  const useCopy = canCopy && copy
  const parallel = !!preset?.supports_tasks
  const reading = kind === 'research'
  const work = tasks.map((task) => task.trim()).filter(Boolean)
  const blocked = !coderChoice ? reading ? '使えるモデルがありません。設定でサブスクリプションか API を有効にしてください。' : '「Code」に使える実行元がありません。設定でサブスクリプションか API を有効にしてください。'
    : preset?.supports_evaluator && !reviewerChoice ? 'レビューに使えるモデルがありません。' : null
  const ready = !!preset && !blocked && (parallel ? work.length > 0 : !!goal.trim())

  // Planning only writes text: an executor for Code alone can't do it, then the reviewer's model does
  const plannerChoice = reviewers.find((item) => item.key === planner) ?? reviewers.find((item) => item.key === coderChoice?.key) ?? reviewerChoice

  async function start() {
    if (!ready || !coderChoice || busy) return
    askToNotify()
    setBusy(true)
    setError(null)
    try {
      const verify = contract?.enabled && !reading ? command.trim() : ''
      const saved = contract?.contract
      // Kept for the next time, together: saving one must not lose the other
      const nextRubric = preset!.supports_evaluator ? rubric.trim() || null : saved?.rubric_path ?? null
      if (verify && (verify !== saved?.command || nextRubric !== (saved.rubric_path ?? null))) {
        const next = await api.saveVerifyContract(project, { command: verify, timeout: saved?.timeout, rubric_path: nextRubric })
        setContract((value) => value && { ...value, contract: next.contract })
      }
      onStarted(await api.createWorkflow({
        kind, project, goal: goal.trim(), tasks: parallel ? work : [], coder: coderChoice.target,
        planner: plannerChoice?.target ?? null,
        evaluator: preset!.supports_evaluator ? reviewerChoice!.target : null, verifier: verifierChoice?.target ?? null,
        rubric_path: preset!.supports_evaluator ? rubric.trim() : null, review_parts: !!preset!.supports_evaluator && parts,
        verify_command: verify || null, max_attempts: attempts, use_worktree: useCopy, auto_commit: commit,
        approval_mode: permissions.approval_mode, auto_approve: permissions.auto_approve.filter((id) => gates.some((gate) => gate.id === id)), allow_rules: permissions.allow_rules,
      }))
    } catch (caught) {
      setError(message(caught, '開始できませんでした'))
    } finally {
      setBusy(false)
    }
  }

  const step = 'mb-2 mt-6 text-sm font-medium'
  return <form onSubmit={(event) => { event.preventDefault(); void start() }}>
    <h2 className="text-lg font-semibold">作業をまとめて任せる</h2>

    {journalDraft(project) && <p className="mt-2 text-sm text-muted">Management #{journalDraft(project)?.task} からの下書きです。内容を確認して開始してください。</p>}
    <h3 className={step}>1. 進め方</h3>
    <div role="radiogroup" aria-label="進め方" className={`grid gap-2 ${width >= 760 ? 'grid-cols-4' : width >= 420 ? 'grid-cols-2' : ''}`}>
      {presets.map((item) => <button key={item.kind} type="button" role="radio" aria-checked={item.kind === kind} onClick={() => setKind(item.kind)}
        className={`rounded-xl border p-3 text-left ${item.kind === kind ? 'border-accent bg-accent/5' : 'border-border hover:border-accent/60'}`}>
        <span className="block text-sm font-medium">{item.name}</span>
      </button>)}
    </div>
    {preset && <div className="mt-3 rounded-xl border border-border bg-surface p-3">
      <div className="overflow-x-auto"><GraphCanvas graph={preset.graph} width={width - 26} /></div>
    </div>}

    <h3 className={step}>2. 頼むこと</h3>
    {parallel ? <div className="space-y-2">
      {tasks.map((task, index) => <div key={index} className="flex gap-2">
        <textarea aria-label={`作業 ${index + 1}`} rows={2} value={task} onChange={(event) => setTasks(tasks.map((item, at) => at === index ? event.target.value : item))} className={field} />
        {tasks.length > 1 && <button type="button" onClick={() => setTasks(tasks.filter((_, at) => at !== index))} aria-label={`作業 ${index + 1} を外す`} className="shrink-0 self-start rounded-lg p-2 text-muted hover:text-danger"><Trash2 className="size-4" aria-hidden /></button>}
      </div>)}
      {tasks.length < 20 && <button type="button" onClick={() => setTasks([...tasks, ''])} className="flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-sm text-muted hover:text-fg"><Plus className="size-4" aria-hidden />作業を足す</button>}
    </div> : <textarea aria-label="頼むこと" rows={4} value={goal} onChange={(event) => setGoal(event.target.value)} className={field} />}

    <h3 className={step}>{reading ? '3. 使うモデル' : '3. 使うモデルとチェック'}</h3>
    <div className={`grid gap-3 ${width >= 640 ? 'grid-cols-2' : ''}`}>
      {(preset?.supports_evaluator || reading) && <label className="block text-xs text-muted">{reading ? '分担とまとめ' : '計画'}
        <select aria-label={reading ? '分担とまとめをするモデル' : '計画するモデル'} value={plannerChoice?.key ?? ''} onChange={(event) => setPlanner(event.target.value)} className={`${field} mt-1 text-fg`}>
          {reviewers.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label>}
      <label className="block text-xs text-muted">{reading ? '調査' : '実装'}
        <select aria-label={reading ? '調査するモデル' : '実装するモデル'} value={coderChoice?.key ?? ''} onChange={(event) => setCoder(event.target.value)} className={`${field} mt-1 text-fg`}>
          {!workers.length && <option value="">使えるモデルがありません</option>}{workers.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label>
      {preset?.supports_evaluator && <label className="block text-xs text-muted">実地確認
        <select aria-label="実地確認するモデル" value={verifierChoice?.key ?? ''} disabled={!canTry} onChange={(event) => setVerifier(event.target.value)} className={`${field} mt-1 text-fg disabled:opacity-50`}>
          <option value="">{canTry ? '使わない' : '使えません（コマンドの実行が許可されていません）'}</option>{coders.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label>}
      {preset?.supports_evaluator && <label className="block text-xs text-muted">レビュー
        <select aria-label="レビューするモデル" value={reviewerChoice?.key ?? ''} onChange={(event) => setReviewer(event.target.value)} className={`${field} mt-1 text-fg`}>
          {reviewers.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label>}
      {!reading && <label className="block text-xs text-muted">チェックに使うコマンド
        <input aria-label="チェックに使うコマンド" value={command} disabled={!contract?.enabled} onChange={(event) => setCommand(event.target.value)} placeholder="npm test" className={`${field} mt-1 font-mono text-[13px] text-fg disabled:opacity-50`} /></label>}
    </div>
    {[coderChoice, plannerChoice, reviewerChoice, verifierChoice].some((item) => item?.executor.kind === 'router') && <p className="mt-1.5 text-xs text-muted">自動ルーティングは、段階ごとに内容と費用からモデルを選びます。やり直しでは強いモデルに上げ、{preset?.supports_evaluator ? '実地確認とレビューには実装と別のモデルを使います。' : '混雑時は別のモデルに切り替えます。'}</p>}
    {reading && <p className="mt-1.5 text-xs text-muted">読み取りだけで進みます。調査は3〜5件に分かれ、その分だけモデルを使います。</p>}
    {!reading && <>
    {contract && !contract.enabled && <p className="mt-1.5 text-xs text-warn">コマンドの実行が許可されていないため、自動チェックなしで進みます（設定の「対話型端末」と .env の OMNI_ALLOW_TERMINAL=true が必要です）。</p>}
    {contract?.enabled && !command.trim() && <p className="mt-1.5 text-xs text-warn">コマンドが空だと、自動チェックなしで1回だけ実装します。</p>}
    <h3 className={step}>4. 権限と承認</h3>
    <GraphPermissions value={permissions} gates={gates} fanout={parallel} config={shell.config} width={width} check={contract?.enabled ? command.trim() : null} onChange={(value) => {
      setPicked(value)
      // Allowed commands belong to one run: another project must not get them unnoticed
      try { localStorage.setItem(CHOSEN, JSON.stringify({ ...value, allow_rules: [] })) } catch { /* storage disabled */ }
    }} />
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer text-muted">くわしい設定</summary>
      <div className="mt-2 space-y-2 pl-1">
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={commit} onChange={(event) => setCommit(event.target.checked)} />
          <span>完了したら変更をコミット<span className="block text-xs text-muted">グラフが変えたファイルだけが対象です。始める前から変更のあったファイルは含めません。</span></span></label>
        <label className={`flex items-start gap-2 ${canCopy ? '' : 'opacity-60'}`}><input type="checkbox" className="mt-1" disabled={!canCopy} checked={useCopy} onChange={(event) => setCopy(event.target.checked)} />
          <span>作業コピーで進める<span className="block text-xs text-muted">{canCopy ? `別のフォルダとブランチを作って進めます。${parallel ? '作業は同時に進みます。' : ''}コミットしていない変更はコピーに入りません。` : 'Git の最初のコミットと、フォルダ作成の許可が必要です。'}</span></span></label>
        <label className="flex items-center gap-2">やり直しの上限
          <input type="number" min={1} max={20} value={attempts} onChange={(event) => setAttempts(Math.max(1, Math.min(20, Number(event.target.value) || 1)))} className="w-16 rounded-lg border border-border bg-bg px-2 py-1 text-center" />回</label>
        {preset?.supports_evaluator && <>
          <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={parts} onChange={(event) => setParts(event.target.checked)} />
            <span>観点別に分けてレビュー<span className="block text-xs text-muted">正しさ・安全性・テストを別々に確認します。レビューの使用量は約3倍になります。</span></span></label>
          <label className="block text-xs text-muted">レビュー基準のファイル
            <input aria-label="レビュー基準のファイル" value={rubric} onChange={(event) => setRubric(event.target.value)} placeholder="docs/REVIEW.md" className={`${field} mt-1 max-w-sm font-mono text-[13px] text-fg`} /></label>
        </>}
      </div>
    </details>
    </>}
    {(error || blocked) && <p role="alert" className="mt-3 text-sm text-danger">{error ?? blocked}</p>}
    <button type="submit" disabled={!ready || busy} className="mt-5 flex items-center gap-2 rounded-xl bg-accent px-5 py-2.5 text-sm font-medium text-accent-fg disabled:opacity-40">
      <Play className="size-4" aria-hidden />{busy ? '開始しています…' : '始める'}</button>
  </form>
}

// --- One run ---------------------------------------------------------------------------------------------------------

function stateOf(run: WorkflowRun, id: string): NodeState {
  const step = run.steps.findLast((item) => item.node_id === id)
  if (run.current_node === id) {
    if (working(run)) return 'running'
    if (run.status === 'waiting_approval') return 'waiting'
    if (run.status === 'failed') return 'failed'
    if (run.status !== 'complete') return 'stopped'
  }
  return step?.status === 'ok' ? 'done' : step?.status === 'fail' ? 'failed' : 'todo'
}

function Run({ run, preset, width, visible, shell, tabId, onChange, onDelete }: {
  run: WorkflowRun; preset?: WorkflowPreset; width: number; visible: boolean; shell: Shell; tabId: string; onChange: (run: WorkflowRun) => void; onDelete: () => void
}) {
  const [picked, setPicked] = useState<string | null>(null)
  const [attempt, setAttempt] = useState<{ node: string; text: string } | null>(null)
  const draft = useDraft(`${run.id}:${run.step_seq}`)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [broken, setBroken] = useState(false)
  const [again, setAgain] = useState(0)
  const [permitting, setPermitting] = useState(false)
  const [chosen, setChosen] = useState<WorkflowPermissions | null>(null) // until the server has it
  const { entries, failed: unread, receive } = useWorkflowOutput(run, visible)
  const refreshInbox = useRef(shell.refreshInbox)
  refreshInbox.current = shell.refreshInbox

  useEffect(() => {
    if (!visible || !working(run)) return
    let current = true
    const refresh = () => { api.workflow(run.id).then((latest) => { if (current) onChange(latest) }).catch(() => { /* the next event tries again */ }) }
    const source = new EventSource(api.workflowEventsUrl(run.id))
    for (const name of ['step_started', 'step_finished', 'step_replayed', 'gate', 'status']) source.addEventListener(name, refresh)
    for (const name of OUTPUT_EVENTS) source.addEventListener(name, (event) => receive(name, JSON.parse((event as MessageEvent).data)))
    for (const name of ['permission', 'permission_resolved', 'gate']) source.addEventListener(name, () => refreshInbox.current())
    source.addEventListener('loop', (event) => {
      const data = JSON.parse((event as MessageEvent).data) as { node_id: string; kind: string; attempt: number }
      const text = { attempt_started: `${data.attempt}回目を実装中`, turn_finished: `${data.attempt}回目をチェック中`, verify_finished: `${data.attempt}回目のチェック済み` }[data.kind]
      setAttempt(text ? { node: data.node_id, text } : null)
    })
    source.onopen = () => setBroken(false)
    source.onerror = () => {
      if (!current) return
      refresh()
      // Closed for good (the server restarted): connect again after a while. Otherwise the browser retries by itself.
      if (source.readyState === EventSource.CLOSED) window.setTimeout(() => { if (current) setAgain((value) => value + 1) }, 3000)
      setBroken(true)
    }
    refresh()
    return () => { current = false; source.close(); setBroken(false) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run.id, working(run), visible, again])

  async function act(action: () => Promise<WorkflowRun>, fallback: string) {
    setBusy(true)
    setError(null)
    try {
      onChange(await action())
      shell.refreshInbox()
      void shell.refreshProjects()
    } catch (caught) {
      setError(message(caught, fallback))
      api.workflow(run.id).then(onChange).catch(() => { /* the first error is shown */ })
    } finally {
      setBusy(false)
    }
  }
  const restore = (project: string, checkpoint: string, label: string) => void act(() => api.restoreCopy(run.id, { project, checkpoint, label }), '戻せませんでした')
  function turnBack(turn: WorkflowTurn, name: string) {
    const label = `${preset?.graph.nodes.find((item) => item.id === turn.node_id)?.label ?? '作業'}${name === '作業' ? '' : ` ${name}`}`
    if (window.confirm(`作業コピーのファイルとコミットを「${label}」の前の状態に戻します。今の状態は保存され、あとで取り消せます。`)) restore(turn.project, turn.id, label)
  }
  const gate = run.status === 'waiting_approval' ? run.pending_gate : null
  // Lines are commented on where the work can still go back to its author
  const notes: Notes | undefined = gate?.node_id === 'finish_gate' && gate.options.includes('revise') ? { list: draft.notes, save: draft.save, remove: draft.remove } : undefined
  const answer = compose(draft.comment, notes ? draft.notes : [])
  function decide(decision: 'approve' | 'revise' | 'reject') {
    if (decision === 'approve' && notes?.list.length && !window.confirm(`差分へのコメント ${notes.list.length} 件は送られません。承認して続けますか？`)) return
    void act(async () => {
      const next = await api.answerWorkflowGate(run.id, decision, decision === 'revise' ? answer : '')
      draft.clear()
      return next
    }, '判断を送れませんでした')
  }
  const asks = working(run) ? shell.approvals.filter((item) => item.workflow_id === run.id && item.kind !== 'workflow_gate') : []
  const gates = preset?.graph.nodes.filter((item) => item.role === 'human') ?? []
  const permissions = chosen ?? permissionsOf(run, shell.config)
  const ended = run.status === 'complete' || run.status === 'failed' || run.status === 'cancelled'
  const nodeState = (id: string): NodeState => { const state = stateOf(run, id); return state === 'running' && asks.length ? 'waiting' : state }
  // At a gate and at the end, the work that led there is what there is to look at
  const lastWork = run.steps.findLast((step) => preset?.graph.nodes.some((item) => item.id === step.node_id && item.role === 'ai'))?.node_id
  const current = preset?.graph.nodes.find((item) => item.id === run.current_node)
  const node: GraphNode | undefined = preset?.graph.nodes.find((item) => item.id === (picked ?? (current && current.role !== 'human' ? current.id : lastWork)))
  const recorded = node && entries?.some((item) => item.type === 'turn' && item.node_id === node.id)
  const steps = node ? run.steps.filter((step) => step.node_id === node.id) : []
  const commits = Array.isArray(run.state.commits) ? run.state.commits as WorkflowCommit[] : []
  const results = Array.isArray(run.state.fanout_results) ? run.state.fanout_results as { project?: string }[] : []
  const copies = [run.state.work_project, ...results.map((item) => item.project)].filter((name): name is string => typeof name === 'string' && name !== run.project)
  const journal = journalResult(run.project, run.id, run.status)
  const goal = typeof run.config.goal === 'string' ? run.config.goal : ''
  const tasks = Array.isArray(run.config.tasks) ? run.config.tasks as string[] : []
  const check = typeof run.config.verify_command === 'string' ? run.config.verify_command : null
  const target = (key: string) => run.config[key] as { provider: string; model: string } | null | undefined
  const reviewed = run.kind === 'plan-code-review'
  const reading = run.kind === 'research'
  const report = typeof run.state.report === 'string' ? run.state.report : ''
  const restored = Object.entries((run.state.restored ?? {}) as Record<string, Restored>)
  const models = ([[reviewed ? '計画' : reading && '分担とまとめ', target('planner') ?? target('coder')], [reading ? '調査' : '実装', target('coder')], [reviewed && '実地確認', target('verifier')], [reviewed && 'レビュー', target('evaluator') ?? target('coder')]] as const)
    .flatMap(([label, value]) => label && value ? [`${label}: ${modelName(shell, value.provider, value.model)}`] : [])
  const place = copies.length ? copies.join('、') : run.config.use_worktree ? '作業コピー' : run.project
  const checking = attempt?.node === run.current_node && attempt.text.includes('チェック中')

  return <article>
    <div className="flex flex-wrap items-start gap-2">
      <div className="min-w-0 flex-1"><h2 className="break-words text-lg font-semibold">{run.title}</h2>
        <p className="text-sm"><span role="status" className={STATUS[asks.length ? 'waiting_approval' : run.status].tone}>{STATUS[asks.length ? 'waiting_approval' : run.status].text}</span><span className="text-muted"> · {preset?.name ?? run.kind}</span></p></div>
      {(run.status === 'interrupted' || run.status === 'paused') && <button disabled={busy} onClick={() => void act(() => api.resumeWorkflow(run.id), '再開できませんでした')}
        className="flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm text-accent-fg disabled:opacity-50"><RotateCcw className="size-4" aria-hidden />続きから再開</button>}
      <button disabled={busy} onClick={async () => {
        setBusy(true); setError(null)
        try {
          const res = await api.openWorkflowSubagent(run.id, { role: 'implementer', node_id: node?.id ?? null })
          shell.refreshConversations()
          shell.open({ kind: 'chat', project: res.project, ref: res.conversation_id }, 'beside', tabId)
          shell.notify('サブエージェントとの会話を開きました')
        } catch (caught) { setError(message(caught, 'サブエージェントを開けませんでした')) }
        finally { setBusy(false) }
      }} className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-raised disabled:opacity-50" title="このグラフの文脈を引き継いで分割画面で直接会話・追加指示">
        <MessageSquare className="size-4" aria-hidden />サブエージェントと会話
      </button>
      <button disabled={busy} onClick={async () => {
        setBusy(true); setError(null)
        try {
          const res = await api.openWorkflowSubagent(run.id, {
            role: 'verifier', node_id: node?.id ?? null,
            message: 'このグラフの変更内容・テスト・境界条件を独立した視点で検証し、問題点と修正案を報告してください。',
          })
          shell.refreshConversations()
          shell.open({ kind: 'chat', project: res.project, ref: res.conversation_id }, 'beside', tabId)
          shell.notify(res.started ? '独立検証サブエージェントを開始しました' : '独立検証チャットを開きました')
        } catch (caught) { setError(message(caught, '独立検証を開始できませんでした')) }
        finally { setBusy(false) }
      }} className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-raised disabled:opacity-50" title="別コンテキストの検証サブエージェントを分割画面で起動">
        <ShieldCheck className="size-4" aria-hidden />別AIで検証
      </button>
      {(working(run) || run.status === 'waiting_approval') && <button disabled={busy} onClick={() => void act(async () => { await api.cancelWorkflow(run.id); return api.workflow(run.id) }, '停止できませんでした')}
        className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm text-muted hover:text-danger disabled:opacity-50"><Square className="size-4" aria-hidden />停止</button>}
      {!working(run) && <button disabled={busy} onClick={onDelete} className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm text-muted hover:text-danger disabled:opacity-50"><Trash2 className="size-4" aria-hidden />削除</button>}
    </div>
    {!reading && <div className="mt-2 rounded-xl border border-border text-sm">
      <div className="flex items-center gap-2 px-3 py-2"><ShieldCheck className="size-4 shrink-0 text-muted" aria-hidden /><span className="min-w-0 flex-1 text-xs">{permissionSummary(permissions, gates)}</span>
        {!ended && <button onClick={() => setPermitting(!permitting)} aria-expanded={permitting} className="shrink-0 rounded-lg border border-border px-2.5 py-1 text-xs hover:bg-raised">{permitting ? '閉じる' : '権限を変更'}</button>}</div>
      {permitting && !ended && <div className="border-t border-border p-3"><GraphPermissions value={permissions} gates={gates} fanout={run.kind === 'parallel-fanout'} config={shell.config} width={width - 26} busy={busy} check={check}
        onChange={(value) => { setChosen(value); void act(() => api.setWorkflowPermissions(run.id, value), '権限を変更できませんでした').finally(() => setChosen(null)) }} /></div>}
    </div>}
    <p aria-label="使うものと場所" className="mt-2 break-words px-1 text-xs text-muted">{[...models, ...(reading ? ['読み取りだけ'] : [`チェック: ${check ?? 'なし'}`]), `場所: ${place}`, ...(run.usage?.costUsd !== undefined ? [`費用の合計: ${costText(run.usage)}`] : [])].join(' · ')}</p>
    {journal && <a className="mt-2 inline-block text-sm text-accent underline" href={journal.href} target="_blank" rel="noreferrer">手帳に作業リンクを記録する（{journal.origin}）</a>}
    {(tasks.length > 0 || goal !== run.title) && <details className="mt-2 text-sm"><summary className="cursor-pointer text-muted">頼んだこと</summary>
      {tasks.length ? <ol className="mt-1 list-decimal space-y-1 pl-6">{tasks.map((task, index) => <li key={index} className="whitespace-pre-wrap">{task}</li>)}</ol> : <p className="mt-1 whitespace-pre-wrap">{goal}</p>}</details>}
    {broken && working(run) && <p role="status" className="mt-2 text-xs text-warn">接続が切れました。再接続しています…</p>}
    {error && <p role="alert" className="mt-3 rounded-lg border border-danger/40 bg-danger/10 p-2.5 text-sm text-danger">{error}</p>}
    {run.error && <p className="mt-3 whitespace-pre-wrap break-words rounded-lg border border-danger/40 bg-danger/10 p-2.5 text-sm text-danger">{run.error.message}</p>}

    {preset && <div className="mt-3 overflow-x-auto rounded-xl border border-border bg-surface p-3">
      <GraphCanvas graph={preset.graph} width={width - 26} stateOf={(item) => nodeState(item.id)} selected={node?.id} onSelect={setPicked}
        note={(item) => attempt?.node === item.id && stateOf(run, item.id) === 'running' ? attempt.text : null} />
    </div>}

    {working(run) && entries && <Now entries={entries} tasks={tasks} asks={asks} shell={shell} labelOf={(id) => preset?.graph.nodes.find((item) => item.id === id)?.label ?? '作業'}
      otherwise={checking ? { text: '自動チェックを実行しています', code: check } : { text: `${current?.label ?? '次の段階'}を進めています` }} />}

    {asks.map((item) => <div key={item.request_id} className="mt-4"><ApprovalCard ask={{ ...item, requestId: item.request_id, tool_call_id: item.request_id }} agent={askedBy(run, item, preset?.graph.nodes.find((part) => part.id === item.node_id)?.label)} project={item.place ?? item.project} scope="実行"
      onAnswer={async (outcome, reason) => {
        setError(null)
        try { await api.answerWorkflowPermission(run.id, item.request_id, outcome, reason) } catch (caught) { setError(caught instanceof ApiError && caught.status === 404 ? 'この確認はすでに終わっています' : message(caught, '回答を送れませんでした')) }
        shell.refreshInbox()
      }} /></div>)}

    {gate && <section aria-label={gate.title} className="mt-4 rounded-xl border border-warn/60 bg-warn/5 p-4">
      <h3 className="flex items-center gap-2 font-semibold"><ShieldAlert className="size-4.5 shrink-0 text-warn" aria-hidden />{gate.title}</h3>
      <p className="mt-1 text-sm">{gate.prompt}</p>
      {gate.preview && <div className="markdown mt-3 max-h-[50vh] [&_p]:whitespace-pre-wrap overflow-y-auto rounded-lg border border-border bg-bg p-3 text-sm"><Markdown text={gate.preview} project={run.project} projects={shell.projects} onOpenFile={(target) => shell.openFile(target, tabId)} /></div>}
      {gate.options.includes('revise') && <textarea aria-label="直してほしいこと" rows={2} value={draft.comment} onChange={(event) => draft.setComment(event.target.value)} placeholder="直してほしいこと" className={`${field} mt-3`} />}
      {!!notes?.list.length && <ul aria-label="差分へのコメント" className="mt-2 divide-y divide-border rounded-lg border border-border bg-bg text-sm">{notes.list.map((note) => <li key={placeOf(note)} className="flex items-start gap-2 px-2.5 py-1.5">
        <span className="min-w-0 flex-1"><code className="block break-all text-xs text-muted">{placeOf(note)}</code><span className="whitespace-pre-wrap break-words">{note.text}</span></span>
        <button onClick={() => notes.remove(note)} aria-label={`${placeOf(note)} のコメントを外す`} className="shrink-0 p-1 text-muted hover:text-danger"><X className="size-4" aria-hidden /></button></li>)}</ul>}
      {answer.length > COMMENT_LIMIT && <p role="alert" className="mt-2 text-sm text-danger">修正の指示が長すぎます（{answer.length.toLocaleString()} / {COMMENT_LIMIT.toLocaleString()} 文字）</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        {gate.options.includes('approve') && <button disabled={busy} onClick={() => decide('approve')} className="flex items-center gap-1.5 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-accent-fg disabled:opacity-50"><Check className="size-4" aria-hidden />承認して続ける</button>}
        {gate.options.includes('revise') && <button disabled={busy || !answer || answer.length > COMMENT_LIMIT} onClick={() => decide('revise')} className="flex items-center gap-1.5 rounded-lg border border-border bg-bg px-3 py-2 text-sm disabled:opacity-40"><RotateCcw className="size-4" aria-hidden />修正を指示</button>}
        {gate.options.includes('reject') && <button disabled={busy} onClick={() => { if (window.confirm('ここで終わりにしますか？')) decide('reject') }} className="ml-auto rounded-lg px-3 py-2 text-sm text-danger disabled:opacity-50">却下して終える</button>}
      </div>
    </section>}

    {report && <section aria-label="調査の報告" className="mt-4 rounded-xl border border-border p-4 text-sm">
      <div className="markdown"><Markdown text={report} project={run.project} projects={shell.projects} onOpenFile={(target) => shell.openFile(target, tabId)} /></div></section>}

    {!working(run) && restored.map(([name, item]) => <div key={name} role="status" className="mt-4 flex flex-wrap items-center gap-2 rounded-xl border border-warn/60 bg-warn/5 px-3 py-2 text-sm">
      <p className="min-w-0 flex-1 basis-64 break-words">{item.undone ? `「${item.label}」の前に戻した操作を取り消しました。` : `作業コピーを「${item.label}」の前の状態に戻しました。`}
        {item.stale && <span className="block text-xs text-muted">これまでの確認結果は、今の内容と合いません。</span>}<span className="block break-all text-xs text-muted">{name}</span></p>
      <button disabled={busy} onClick={() => restore(name, item.id, item.label)} className="shrink-0 rounded-lg border border-border bg-bg px-2.5 py-1.5 text-xs hover:bg-raised disabled:opacity-50">{item.undone ? 'もう一度戻す' : '取り消す'}</button></div>)}

    {commits.length > 0 && <section aria-label="コミットの結果" className="mt-4 rounded-xl border border-border px-3 py-2 text-sm">
      <ul className="space-y-1.5">{commits.map((item) => <li key={item.project}>
        {item.commit ? <p className="flex items-start gap-2"><GitCommitHorizontal className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden /><span className="min-w-0 flex-1 break-words">{item.subject}<span className="block break-all text-xs text-muted">{item.commit} · {item.files} ファイル{item.project !== run.project && ` · ${item.project}`}</span></span></p>
          : <p className={item.error ? 'text-warn' : 'text-muted'}>{item.error ? `コミットしませんでした: ${item.error}` : item.already ? 'AI がコミット済みです。' : 'コミットする変更はありませんでした。'}</p>}
        {!!item.skipped?.length && <p className="break-all text-xs text-warn">始める前から変更があったため、または対象外のため、含めていません: {item.skipped.join('、')}</p>}</li>)}</ul>
    </section>}

    {copies.length > 0 && !working(run) && <Copies key={restored.map(([, item]) => item.id).join()} project={run.project} only={copies} notes={notes} shell={shell} tabId={tabId} visible={visible} />}
    {!copies.length && !working(run) && gate?.node_id !== 'plan_gate' && run.steps.some((item) => item.node_id === 'coder' || item.node_id === 'coder_verify' || item.node_id === 'fanout')
      && <FolderChanges project={run.project} version={`${run.id}:${run.step_seq}:${run.status}`} notes={notes} shell={shell} tabId={tabId} />}

    {node && <section aria-label={`${node.label} の内容`} className="mt-5">
      <h3 className="text-sm font-medium">{node.label}<span className="ml-2 font-normal text-muted">{NODE_STATE[nodeState(node.id)]}</span></h3>
      {!steps.length && <p className="mt-2 text-sm text-muted">まだ実行していません。</p>}
      {steps.map((step, index) => <Step key={step.idempotency_key} step={step} recorded={!!recorded} number={steps.length > 1 ? index + 1 : null} run={run} shell={shell} tabId={tabId} />)}
      {unread && !entries && <p className="mt-2 text-sm text-danger">作業の記録を読み込めませんでした。</p>}
      {entries && <NodeOutput node={node.id} entries={entries} tasks={tasks} onRestore={working(run) || busy ? undefined : turnBack} shell={shell} tabId={tabId} />}
      {entries && !recorded && node.role === 'ai' && steps.some((step) => step.finished_at) && <p className="mt-2 text-xs text-muted">この実行には、作業の記録が残っていません。</p>}
    </section>}
  </article>
}

type Attempt = { attempt: number; turn_status?: string; turn_error?: string | null; verify?: { ok: boolean; exit_code?: number; timed_out?: boolean; error_excerpt?: string } | null }
const CRITERIA: Record<string, string> = { goal: '目標と計画を満たす', correct: '正しく動く', safe: '安全', tests: 'テストがある', rubric: 'プロジェクトの基準' }
const VERDICT = { pass: { text: '合格', tone: 'text-ok' }, revise: { text: '要修正', tone: 'text-danger' }, unclear: { text: '確認できず', tone: 'text-warn' } }

type LoopResult = { ok?: boolean; reason?: string; attempts?: Attempt[]; text?: string; error?: string | null }

/** `recorded`: the turns are shown in full below, so only the outcome is left to say here */
function Step({ step, recorded, number, run, shell, tabId }: { step: WorkflowStep; recorded: boolean; number: number | null; run: WorkflowRun; shell: Shell; tabId: string }) {
  const patch = (step.result?.state_patch ?? {}) as Record<string, unknown>
  const loop = recorded ? undefined : (patch.coder_result ?? patch.verify_loop) as LoopResult | undefined
  const review = patch.evaluation as Evaluation | undefined
  const findings = patch.findings as { title: string; ok: boolean; error: string }[] | undefined
  const parts = patch.fanout_results as { index: number; task: string; ok: boolean; summary?: string; changed_files?: string[] }[] | undefined
  const trial = patch.trial as Trial | undefined
  if (recorded && patch.plan) return null
  const prose = [patch.plan, patch.aggregate_report, loop?.text].filter((text): text is string => typeof text === 'string' && !!text.trim())
  if (!step.summary && !prose.length && !loop && !review && !parts) return null
  return <div className="mt-2 rounded-xl border border-border p-3 text-sm">
    {number && <p className="mb-1 text-xs text-muted">{number}回目</p>}
    {step.summary && !prose.some((text) => text.includes(step.summary)) && <p className="whitespace-pre-wrap break-words">{step.summary}</p>}
    {prose.map((text, index) => <div key={index} className="markdown mt-2 max-h-96 overflow-y-auto"><Markdown text={text} project={run.project} projects={shell.projects} onOpenFile={(target) => shell.openFile(target, tabId)} /></div>)}
    {loop?.error && <p className="mt-1 text-danger">{loop.error}</p>}
    {!!loop?.attempts?.length && <ol className="mt-2 space-y-1">{loop.attempts.map((item) => <li key={item.attempt}>
      <details><summary className="cursor-pointer">{item.attempt}回目: <span className={item.verify?.ok ? 'text-ok' : 'text-danger'}>
        {item.verify ? item.verify.ok ? 'チェックに通りました' : item.verify.timed_out ? 'チェックが時間切れ' : `チェックに失敗（終了コード ${item.verify.exit_code}）` : item.turn_error ?? '実装が止まりました'}</span></summary>
        {item.verify?.error_excerpt && <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap rounded-lg bg-surface p-2 font-mono text-xs">{item.verify.error_excerpt}</pre>}</details></li>)}</ol>}
    {trial && <>
      {[trial.summary, trial.reason].filter((text) => text && !step.summary.includes(text)).map((text) => <p key={text} className="mt-1 whitespace-pre-wrap">{text}</p>)}
      {!!trial.tried.length && <ul aria-label="試したこと" className="mt-2 divide-y divide-border rounded-lg border border-border">{trial.tried.map((item, index) => <li key={index} className="px-2.5 py-1.5">
        <p className="flex gap-2"><span className="min-w-0 flex-1 break-words">{item.what}</span><span className={`shrink-0 ${item.ok ? 'text-ok' : 'text-danger'}`}>{item.ok ? '問題なし' : '問題あり'}</span></p>
        {item.result && <p className="whitespace-pre-wrap break-words text-xs text-muted">{item.result}</p>}</li>)}</ul>}
      {!!trial.issues.length && <ul className="mt-1 list-disc pl-5">{trial.issues.map((issue, index) => <li key={index} className="break-words">{issue}</li>)}</ul>}
      <p className="mt-2 text-xs text-muted">実行したコマンド: {trial.commands.length}件{!!trial.steps?.length && ` · 確認手順: ${trial.steps.join('、')}`}</p></>}
    {review && <>{review.summary && !step.summary.includes(review.summary) && <p className="mt-1 whitespace-pre-wrap">{review.summary}</p>}
      {!!review.criteria?.length && <ul aria-label="基準ごとの結果" className="mt-2 divide-y divide-border rounded-lg border border-border">{review.criteria.map((item) => <li key={item.id} className="px-2.5 py-1.5">
        <p className="flex gap-2"><span className="min-w-0 flex-1">{CRITERIA[item.id] ?? item.id}</span><span className={`shrink-0 ${VERDICT[item.verdict].tone}`}>{VERDICT[item.verdict].text}</span></p>
        {item.evidence && <p className="whitespace-pre-wrap break-words text-xs text-muted">{item.evidence}</p>}</li>)}</ul>}
      {!!review.issues?.length && <ul className="mt-1 list-disc pl-5">{review.issues.map((issue, index) => <li key={index}>{typeof issue === 'string' ? issue : Object.values(issue as object).filter((value) => typeof value === 'string').join(' — ')}</li>)}</ul>}</>}
    {findings?.some((item) => !item.ok) && <ul className="mt-1 list-disc pl-5 text-danger">{findings.filter((item) => !item.ok).map((item) => <li key={item.title}>{item.title}: {item.error}</li>)}</ul>}
    {parts?.map((part) => <div key={part.index} className="mt-2 border-t border-border pt-2"><p><span className={part.ok ? 'text-ok' : 'text-danger'}>{part.ok ? '完了' : '失敗'}</span> {part.task}</p>
      {part.summary && <p className="whitespace-pre-wrap text-xs text-muted">{part.summary}</p>}
      {!!part.changed_files?.length && <p className="break-all text-xs text-muted">変更: {part.changed_files.join('、')}</p>}</div>)}
  </div>
}

// --- Working copies --------------------------------------------------------------------------------------------------

/** The copies of the project made for separate jobs: look at the changes, take them over, or remove the folder. */
function Copies({ project, only, notes, shell, tabId, visible }: { project: string; only?: string[]; notes?: Notes; shell: Shell; tabId: string; visible: boolean }) {
  const [items, setItems] = useState<Worktree[]>([])
  const [canCreate, setCanCreate] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [title, setTitle] = useState<string | null>(null)
  const load = useCallback(async () => {
    const [data, refs] = await Promise.all([api.worktrees(project), api.branches(project)])
    setItems(data.items)
    setCanCreate(data.can_create && !!refs.head)
  }, [project])
  useEffect(() => { if (visible) load().catch(() => { /* not a Git project: nothing to show */ }) }, [load, visible])

  async function act(action: () => Promise<unknown>) {
    setBusy(true)
    setError(null)
    try { await action(); await load(); await shell.refreshProjects(); shell.refreshConversations() } catch (caught) { setError(message(caught, '操作に失敗しました')) } finally { setBusy(false) }
  }
  const shown = only ? items.filter((item) => only.includes(item.name)) : items
  if (!shown.length && (only || !canCreate)) return null
  return <section aria-label="作業コピー" className="mt-8">
    <div className="mb-1 flex items-center gap-2"><h3 className="flex-1 text-sm font-medium">{only ? 'この実行の作業コピー' : '作業コピー'}</h3>
      {!only && canCreate && title === null && <button onClick={() => setTitle('')} className="flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-muted hover:bg-raised hover:text-fg"><Plus className="size-3.5" aria-hidden />作業コピーを作る</button>}</div>
    <p className="mb-2 text-xs text-muted">取り込めるのは、コミット済みで、両方のフォルダに未コミットの変更がないときです。</p>
    {error && <p role="alert" className="mb-2 whitespace-pre-wrap text-sm text-danger">{error}</p>}
    {title !== null && <form className="mb-2 flex gap-2" onSubmit={(event) => {
      event.preventDefault()
      void act(async () => {
        const refs = await api.branches(project)
        const made = await api.createWorktree(project, title.trim(), refs.current_ref ?? refs.head!)
        setTitle(null)
        await shell.refreshProjects()
        shell.open({ kind: 'chat', project: made.name, ref: made.conversation_id }, 'tab', tabId)
      })
    }}>
      <input autoFocus aria-label="作業の名前" value={title} maxLength={100} onChange={(event) => setTitle(event.target.value)} placeholder="作業の名前" className={field} />
      <button disabled={busy || !title.trim()} className="shrink-0 rounded-lg bg-accent px-3 text-sm text-accent-fg disabled:opacity-40">作る</button>
      <button type="button" onClick={() => setTitle(null)} className="shrink-0 px-2 text-sm text-muted">やめる</button>
    </form>}
    <ul className="space-y-2">{shown.map((item) => <Copy key={item.name} item={item} opened={!!only} notes={notes} busy={busy} act={act} shell={shell} tabId={tabId} />)}</ul>
  </section>
}

function Copy({ item, opened, notes, busy, act, shell, tabId }: { item: Worktree; opened: boolean; notes?: Notes; busy: boolean; act: (action: () => Promise<unknown>) => Promise<void>; shell: Shell; tabId: string }) {
  const [result, setResult] = useState<WorktreeResult | null>(null)
  const [diff, setDiff] = useState<{ path: string; data: FileDiff } | null>(null)
  const [error, setError] = useState<string | null>(null)
  // The result of a run is there to be looked at
  useEffect(() => { if (opened) api.worktreeResult(item.name).then(setResult).catch(() => { /* the button tells why */ }) }, [opened, item.name])
  const files = result ? [...new Set([...result.paths, ...result.changes.untracked.map((change) => change.path)])] : []
  function open(path: string) {
    if (diff?.path === path) { setDiff(null); return }
    const untracked = result!.changes.untracked.some((change) => change.path === path)
    ;(untracked ? api.diff(item.name, path, 'untracked') : api.worktreeDiff(item.name, path)).then((data) => setDiff({ path, data })).catch((caught) => setError(message(caught, '差分を読み込めませんでした')))
  }
  /** Uncommitted work is only lost after a second question that says so */
  async function removeFolder() {
    const { changes } = await api.worktreeResult(item.name)
    const lost = new Set([...changes.staged, ...changes.unstaged, ...changes.untracked].map((change) => change.path))
    if (!lost.size) {
      try { await api.removeWorktree(item.name); return } catch (caught) {
        if (!(caught instanceof ApiError && caught.status === 409 && caught.message.includes('変更'))) throw caught
        if (!window.confirm(`${caught.message}\n\nコミットしていない内容を捨てて、フォルダを削除しますか？ 元に戻せません。`)) return
      }
    } else if (!window.confirm(`コミットしていない変更 ${lost.size} 件を捨てて削除しますか？ 元に戻せません。\n\n${[...lost].slice(0, 10).join('\n')}${lost.size > 10 ? '\n…' : ''}`)) return
    await api.removeWorktree(item.name, true)
  }
  const button = 'flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs hover:bg-raised disabled:opacity-40'
  return <li className="rounded-xl border border-border p-3">
    <p className="break-words text-sm font-medium">{item.title}</p>
    <p className="break-all text-xs text-muted">{item.branch}{item.conversation?.active_run ? ' · 実行中' : ''}</p>
    <div className="mt-2 flex flex-wrap gap-1.5">
      <button aria-expanded={!!result} onClick={() => { if (result) setResult(null); else api.worktreeResult(item.name).then((data) => { setResult(data); setError(null) }).catch((caught) => setError(message(caught, '変更を読み込めませんでした'))) }} className={button}>
        <ChevronDown className={`size-3.5 ${result ? 'rotate-180' : ''}`} aria-hidden />変更を見る</button>
      {item.conversation && <button onClick={() => shell.open({ kind: 'chat', project: item.name, ref: item.conversation_id }, 'tab', tabId)} className={button}><MessageSquare className="size-3.5" aria-hidden />チャット</button>}
      <button onClick={() => shell.open({ kind: 'git', project: item.name, ref: null }, 'tab', tabId)} className={button}><FolderGit2 className="size-3.5" aria-hidden />コミットする</button>
      <button disabled={busy} onClick={() => { if (window.confirm(`コミット済みの変更を「${item.source}」の現在のブランチに取り込みます。続けますか？`)) void act(() => api.mergeWorktree(item.name)) }} className={button}><GitMerge className="size-3.5" aria-hidden />元のフォルダへ取り込む</button>
      <button disabled={busy} onClick={() => { if (window.confirm('作業コピーのフォルダを削除します。会話とブランチは残ります。続けますか？')) void act(removeFolder) }} className={`${button} text-danger`}><Trash2 className="size-3.5" aria-hidden />フォルダを削除</button>
    </div>
    {error && <p role="alert" className="mt-2 text-sm text-danger">{error}</p>}
    {result && <div className="mt-2 text-sm">
      {!files.length && <p className="text-muted">変更はありません</p>}
      {files.map((path) => <div key={path}><button onClick={() => open(path)} aria-expanded={diff?.path === path} className="break-all py-0.5 text-left text-accent hover:underline">{path}</button>
        {diff?.path === path && <div className="max-h-96 overflow-auto rounded-lg border border-border"><DiffView diff={diff.data} notes={notes} /></div>}</div>)}
    </div>}
  </li>
}
