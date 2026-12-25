/** What the models of a graph step did: every turn with its edits, commands and decisions, and the checks after it. */
import { useEffect, useRef, useState } from 'react'
import { Check, ChevronRight, LoaderCircle, ShieldCheck, Undo2, X } from 'lucide-react'
import { api, errorText, type ChangeStage, type FileDiff, type InboxApproval, type ProjectChanges, type WorkflowCheck, type WorkflowEntry, type WorkflowTurn } from '../api'
import type { Shell } from '../shell'
import type { Notes } from '../diffNotes'
import DiffView from './DiffView'
import { BlockList, RouteReason, UsageLine } from './MessageView'

const seconds = (from: number, to: number) => { const all = Math.max(0, Math.round((to - from) / 1000)); return all < 60 ? `${all}秒` : `${Math.floor(all / 60)}分${all % 60}秒` }

/** In words, what the last thing a model sent says it is doing. */
function doing(turn: WorkflowTurn): { text: string; code?: string } {
  const block = turn.blocks.findLast((item) => item.type !== 'plan')
  if (!block) return { text: 'モデルの応答を待っています' }
  if (block.type === 'thinking') return { text: '考えています' }
  if (block.type === 'text') return { text: '返答を書いています' }
  if (block.type !== 'tool_call') return { text: '作業しています' }
  if (block.status === 'completed' || block.status === 'failed') return { text: '次の操作を考えています' }
  const what = block.command ?? block.path ?? block.title
  const verb = { execute: 'コマンドを実行しています', edit: '編集しています', read: '読んでいます', search: '検索しています', fetch: 'Web を読んでいます' }[block.kind as string] ?? '操作しています'
  return { text: verb, code: what || undefined }
}

function NowTurn({ turn, name, model, asking }: { turn: WorkflowTurn; name: string; model: string; asking: boolean }) {
  const [now, setNow] = useState(Date.now)
  const moved = useRef(Date.now())
  useEffect(() => { moved.current = Date.now() }, [turn])
  useEffect(() => { const timer = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(timer) }, [])
  const state = asking ? { text: 'あなたの判断を待っています', code: undefined } : doing(turn)
  const quiet = now - moved.current
  return <li className="px-3 py-2">
    <p className="flex items-center gap-2"><LoaderCircle className={`size-4 shrink-0 ${asking ? 'text-warn' : 'animate-spin text-accent'}`} aria-hidden />
      <span className="min-w-0 flex-1 truncate"><span className="font-medium">{name}</span><span className="ml-2 text-xs text-muted">{model}</span></span>
      <span className="shrink-0 text-xs tabular-nums text-muted">{seconds(turn.started_at, Math.max(now, turn.started_at))}</span></p>
    <p className="mt-0.5 pl-6 text-xs text-muted">{state.text}{state.code && <code className="ml-1.5 break-all text-fg">{state.code.split('\n')[0].slice(0, 160)}</code>}
      {!asking && quiet > 20_000 && <span className="ml-1.5 text-warn">（{seconds(0, quiet)}動きなし）</span>}</p>
  </li>
}

/** What is at work at this moment. `otherwise` names the step when no model is: a check, making a copy. */
export function Now({ entries, labelOf, tasks, asks, otherwise, shell }: {
  entries: WorkflowEntry[]; labelOf: (node: string) => string; tasks: string[]; asks: InboxApproval[]; otherwise: { text: string; code?: string | null }; shell: Shell
}) {
  const turns = entries.filter((item): item is WorkflowTurn => item.type === 'turn' && item.status === 'running')
  return <section aria-label="いまの動き" className="mt-3 rounded-xl border border-accent/40 bg-accent/5 text-sm">
    <ul className="divide-y divide-border">{turns.map((turn) => <NowTurn key={turn.id} turn={turn} model={modelName(shell, turn.provider, turn.model)}
      name={turn.task ? `${turn.task}. ${tasks[turn.task - 1]?.split('\n')[0] ?? ''}` : [labelOf(turn.node_id ?? ''), turn.part].filter(Boolean).join(' · ')} asking={asks.some((item) => item.node_id === turn.node_id && (item.task ?? null) === (turn.task ?? null))} />)}
      {!turns.length && <li className="flex items-center gap-2 px-3 py-2"><LoaderCircle className="size-4 shrink-0 animate-spin text-accent" aria-hidden /><span className="min-w-0">{otherwise.text}{otherwise.code && <code className="ml-1.5 break-all text-xs">{otherwise.code}</code>}</span></li>}</ul>
  </section>
}

export function modelName(shell: Shell, provider: string, model: string): string {
  const executor = shell.executors.find((item) => item.id === provider)
  if (provider === 'router') return `自動ルーティング（${executor?.models.find((item) => item.id === model)?.name ?? model}）`
  return `${executor?.label ?? provider} / ${executor?.models.find((item) => item.id === model)?.name ?? model}`
}

function Decisions({ turn }: { turn: WorkflowTurn }) {
  if (!turn.decisions.length) return null
  const refused = turn.decisions.filter((item) => item.outcome === 'deny').length
  const yours = turn.decisions.filter((item) => !item.automatic && item.outcome !== 'deny').length
  const automatic = turn.decisions.length - refused - yours
  return <details className="text-xs">
    <summary className="cursor-pointer text-muted"><ShieldCheck className="mr-1 inline size-3.5" aria-hidden />
      {[automatic && `自動で許可 ${automatic}`, yours && `あなたが許可 ${yours}`].filter(Boolean).join(' · ')}{refused > 0 && <span className="text-danger">{automatic || yours ? ' · ' : ''}拒否 {refused}</span>}</summary>
    <ul className="mt-1 space-y-1 border-l border-border pl-3">{turn.decisions.map((item, index) => <li key={index} className="flex gap-2">
      <span className={`shrink-0 ${item.outcome === 'deny' ? 'text-danger' : 'text-ok'}`}>{item.outcome === 'deny' ? '拒否' : '許可'}{item.automatic ? '（自動）' : '（あなた）'}</span>
      <span className="min-w-0 break-all font-mono">{item.title}{item.reason && <span className="ml-1 font-sans text-muted">— {item.reason}</span>}</span></li>)}</ul>
  </details>
}

function CheckResult({ check }: { check: WorkflowCheck }) {
  const { ok, timed_out: late, exit_code: code, duration, output, error_excerpt: excerpt } = check.data
  const text = output || excerpt
  return <details open={!ok} className={`rounded-lg border px-3 py-2 text-sm ${ok ? 'border-ok/40' : 'border-danger/40'}`}>
    <summary className="cursor-pointer">{ok ? <Check className="mr-1 inline size-4 text-ok" aria-hidden /> : <X className="mr-1 inline size-4 text-danger" aria-hidden />}
      チェック: {ok ? '合格' : late ? '時間切れ' : `失敗（終了コード ${code}）`}{duration !== undefined && <span className="ml-2 text-xs text-muted">{duration.toFixed(1)}秒</span>}</summary>
    <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded bg-surface p-2 font-mono text-xs">{text || '（出力なし）'}</pre>
  </details>
}

function Turn({ turn, checks, open, name, onRestore, shell, tabId }: { onRestore?: (turn: WorkflowTurn, name: string) => void; turn: WorkflowTurn; checks: WorkflowCheck[]; open: boolean; name: string; shell: Shell; tabId: string }) {
  const [shown, setShown] = useState<boolean | null>(null)
  const live = turn.status === 'running'
  const model = modelName(shell, turn.provider, turn.model)
  const expanded = shown ?? open
  return <li className="rounded-xl border border-border">
    <button onClick={() => setShown(!expanded)} aria-expanded={expanded} className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm">
      <ChevronRight className={`size-4 shrink-0 text-muted ${expanded ? 'rotate-90' : ''}`} aria-hidden />
      <span className="min-w-0 flex-1 truncate"><span className="font-medium">{name}</span><span className="ml-2 text-xs text-muted">{model}</span></span>
      <span className="shrink-0 text-xs text-muted">{turn.finished_at ? seconds(turn.started_at, turn.finished_at) : ''}</span>
      {live ? <LoaderCircle className="size-4 shrink-0 animate-spin text-accent" aria-label="実行中" /> : turn.status === 'complete' ? <Check className="size-4 shrink-0 text-ok" aria-label="完了" />
        : <span className="shrink-0 text-xs text-danger">{turn.status === 'cancelled' ? '停止' : '失敗'}</span>}
    </button>
    {expanded && <div className="flex flex-col gap-2 border-t border-border p-3 text-sm">
      <RouteReason usage={turn.usage} />
      <details className="text-xs text-muted"><summary className="cursor-pointer">AI に渡した指示</summary><pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded bg-surface p-2 font-sans">{turn.prompt}</pre></details>
      <BlockList blocks={turn.blocks} live={live} project={turn.project} projects={shell.projects} onOpenFile={(target) => shell.openFile(target, tabId)} />
      {!turn.blocks.length && <p className="text-muted">{live ? '…' : '出力はありません'}</p>}
      {turn.error && <p className="rounded-lg border border-danger/40 px-3 py-2 text-danger">{errorText[turn.error.code] ?? turn.error.message}{errorText[turn.error.code] && turn.error.message && <span className="block text-xs">{turn.error.message}</span>}</p>}
      {checks.map((check) => <CheckResult key={`${check.step_seq}-${check.attempt}`} check={check} />)}
      <Decisions turn={turn} />
      {turn.checkpoint && onRestore && <button onClick={() => onRestore(turn, name)} className="flex items-center gap-1.5 self-start rounded-lg border border-border px-2.5 py-1.5 text-xs hover:bg-raised"><Undo2 className="size-3.5" aria-hidden />作業コピーをこの前の状態に戻す</button>}
      {turn.checkpoint_error && <p className="text-xs text-warn">この前の状態は保存できませんでした: {turn.checkpoint_error}</p>}
      {turn.usage && <p className="text-xs text-muted"><UsageLine usage={turn.usage} model={turn.model} /></p>}
    </div>}
  </li>
}

export function NodeOutput({ node, entries, tasks, onRestore, shell, tabId }: { onRestore?: (turn: WorkflowTurn, name: string) => void; node: string; entries: WorkflowEntry[]; tasks: string[]; shell: Shell; tabId: string }) {
  const turns = entries.filter((item): item is WorkflowTurn => item.type === 'turn' && item.node_id === node)
    .sort((a, b) => (a.step_seq ?? 0) - (b.step_seq ?? 0) || (a.task ?? 0) - (b.task ?? 0) || (parseInt(a.part ?? '') || 0) - (parseInt(b.part ?? '') || 0) || a.started_at - b.started_at)
  if (!turns.length) return null
  const last = turns.at(-1)!
  return <ol aria-label="作業の記録" className="mt-2 space-y-2">{turns.map((turn, index) => {
    const same = turns.filter((item) => item.task === turn.task && item.part === turn.part)
    const count = same.length > 1 ? `${same.indexOf(turn) + 1}回目` : ''
    const name = turn.task ? [`${turn.task}. ${tasks[turn.task - 1]?.split('\n')[0] ?? ''}`, count].filter(Boolean).join(' · ') : [turn.part, count].filter(Boolean).join(' · ') || '作業'
    const checks = entries.filter((item): item is WorkflowCheck => item.type === 'check' && item.step_seq === turn.step_seq && item.task === turn.task && item.attempt === turn.attempt)
    // The same step can run again after a restart: its check belongs to the last try
    const mine = same.some((item) => same.indexOf(item) > same.indexOf(turn) && item.step_seq === turn.step_seq && item.attempt === turn.attempt) ? [] : checks
    return <Turn key={turn.id} turn={turn} checks={mine} name={name} onRestore={onRestore} open={turn.status === 'running' || (turn === last && index === turns.length - 1)} shell={shell} tabId={tabId} />
  })}</ol>
}

/** The uncommitted changes of a folder, each with its diff. */
export function FolderChanges({ project, version, notes, shell, tabId }: { project: string; version: string; notes?: Notes; shell: Shell; tabId: string }) {
  const [changes, setChanges] = useState<ProjectChanges | null>(null)
  const [open, setOpen] = useState<{ path: string; stage: ChangeStage; diff: FileDiff | null } | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let current = true
    api.changes(project).then((data) => { if (current) setChanges(data) }).catch(() => { /* shown in the changes view */ })
    return () => { current = false }
  }, [project, version])
  if (!changes?.is_git) return null
  const files = (['staged', 'unstaged', 'untracked'] as const).flatMap((stage) => changes[stage].map((item) => ({ path: item.path, stage })))
  function toggle(path: string, stage: ChangeStage) {
    if (open?.path === path && open.stage === stage) { setOpen(null); return }
    setOpen({ path, stage, diff: null })
    setError(null)
    api.diff(project, path, stage).then((diff) => setOpen((now) => now?.path === path && now.stage === stage ? { path, stage, diff } : now))
      .catch((caught) => setError(caught instanceof Error ? caught.message : '差分を読み込めませんでした'))
  }
  return <section aria-label="変更されたファイル" className="mt-5">
    <div className="mb-1 flex items-center gap-2"><h3 className="flex-1 text-sm font-medium">未コミットの変更 <span className="font-normal text-muted">{files.length}件</span></h3>
      {files.length > 0 && <button onClick={() => shell.open({ kind: 'git', project, ref: null }, 'tab', tabId)} className="rounded-lg border border-border px-2.5 py-1 text-xs hover:bg-raised">確認してコミット</button>}</div>
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    <ul className="divide-y divide-border rounded-xl border border-border text-sm">{files.map(({ path, stage }) => <li key={`${stage}:${path}`}>
      <button onClick={() => toggle(path, stage)} aria-expanded={open?.path === path && open.stage === stage} className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-raised/60">
        <ChevronRight className={`size-3.5 shrink-0 text-muted ${open?.path === path && open.stage === stage ? 'rotate-90' : ''}`} aria-hidden /><span className="min-w-0 flex-1 break-all">{path}</span>
        {stage === 'untracked' && <span className="shrink-0 text-xs text-ok">新規</span>}</button>
      {open?.path === path && open.stage === stage && open.diff && <div className="max-h-96 overflow-auto border-t border-border"><DiffView diff={open.diff} notes={notes} /></div>}
    </li>)}{!files.length && <li className="px-3 py-2 text-muted">変更はありません</li>}</ul>
  </section>
}
