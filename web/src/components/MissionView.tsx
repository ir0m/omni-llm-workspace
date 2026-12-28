/**
 * Multi-project Mission Board: manage shared contracts, parallel project workflows,
 * one-click verification, and direct split-pane conversations / steering with subagents.
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  ArrowLeft, CheckCircle2, Layers, MessageSquare, Play, Plus, RefreshCw, Send,
  ShieldAlert, ShieldCheck, Square, Trash2, Workflow, XCircle,
} from 'lucide-react'
import {
  api, type Executor, type Mission, type MissionAgent, type MissionRole, type Mode, type Target,
} from '../api'
import type { Shell } from '../shell'
import { startTarget, usable } from './ExecutorPicker'
import { copyOf, shortName } from './ui'

const LIST_WIDTH = 244
const field = 'w-full rounded-lg border border-border bg-bg px-2.5 py-2 text-sm outline-none focus:border-accent'
const btn = 'inline-flex items-center gap-1.5 rounded-lg border border-border bg-bg px-2.5 py-1.5 text-xs hover:bg-raised disabled:opacity-40'
const primaryBtn = 'inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-accent-fg disabled:opacity-40'

const ROLE_LABELS: Record<MissionRole, string> = {
  implementer: '実装',
  verifier: '検証',
  reviewer: 'レビュー',
  researcher: '調査',
}

const LIVE_STATUS: Record<MissionAgent['live_status'], { text: string; tone: string }> = {
  waiting_approval: { text: '判断待ち', tone: 'text-warn font-medium' },
  running: { text: '実行中', tone: 'text-accent font-medium' },
  complete: { text: '完了', tone: 'text-ok' },
  failed: { text: '失敗', tone: 'text-danger' },
  paused: { text: '一時停止', tone: 'text-warn' },
  interrupted: { text: '中断', tone: 'text-warn' },
  cancelled: { text: '停止済み', tone: 'text-muted' },
  active_chat: { text: '会話中', tone: 'text-accent' },
  idle: { text: '待機中', tone: 'text-muted' },
}

type Choice = { key: string; label: string; target: Target }

function modelChoices(executors: Executor[], mode: Mode): Choice[] {
  return executors.filter((ex) => usable(ex, mode)).flatMap((ex) => {
    const first = startTarget(ex)
    return [...ex.models]
      .sort((a, b) => Number(b.id === first.model) - Number(a.id === first.model))
      .map((model) => ({
        key: `${ex.id}::${model.id}`,
        label: ex.kind === 'router' ? `${ex.label}（${model.name}）` : `${ex.label} / ${model.name}`,
        target: { provider: ex.id, model: model.id, effort: model.id === first.model ? first.effort : null },
      }))
  })
}

const errMsg = (caught: unknown, fallback: string) =>
  caught instanceof Error ? caught.message : fallback

export default function MissionView({ missionId, width, visible, shell, tabId, onMission }: {
  missionId: string | null; width: number; visible: boolean; shell: Shell; tabId: string
  onMission: (id: string | null, replace?: boolean) => void
}) {
  const [missions, setMissions] = useState<Mission[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  const put = useCallback((next: Mission) => {
    setMissions((list) => {
      if (!list) return [next]
      return list.some((m) => m.id === next.id) ? list.map((m) => m.id === next.id ? next : m) : [next, ...list]
    })
  }, [])

  const load = useCallback(async () => {
    try {
      const data = await api.missions()
      setMissions(data.missions)
      setError(null)
    } catch (caught) {
      setError(errMsg(caught, 'ミッション一覧を読み込めませんでした'))
    }
  }, [])

  useEffect(() => {
    if (!visible) return
    void load()
  }, [visible, load, shell.approvals])

  const selected = missions?.find((m) => m.id === missionId) ?? null

  useEffect(() => {
    if (!visible || !selected) return
    if (selected.summary.running === 0 && selected.summary.waiting === 0) return
    const timer = window.setInterval(() => {
      api.mission(selected.id).then(put).catch(() => { /* retry next tick */ })
    }, 4000)
    return () => window.clearInterval(timer)
  }, [visible, selected, put])

  const beside = width >= 860
  const list = <ul className="space-y-1">
    {(missions ?? []).map((item) => <li key={item.id}>
      <button onClick={() => onMission(item.id)} aria-current={item.id === missionId ? 'page' : undefined}
        className={`w-full rounded-lg px-2.5 py-2 text-left ${item.id === missionId ? 'bg-raised' : 'hover:bg-raised/60'}`}>
        <span className="block truncate text-sm font-medium">{item.title}</span>
        <span className="mt-0.5 flex items-center justify-between text-xs text-muted">
          <span>{item.summary.total}件 · {item.summary.waiting > 0
            ? <span className="text-warn">判断待ち {item.summary.waiting}</span>
            : item.summary.running > 0 ? <span className="text-accent">実行中 {item.summary.running}</span>
              : `検証済 ${item.summary.verified_ok}/${item.summary.total}`}</span>
          <time className="shrink-0 pl-2">{new Date(item.updated_at).toLocaleDateString('ja-JP', { month: 'numeric', day: 'numeric' })}</time>
        </span>
      </button>
    </li>)}
  </ul>

  return <div className="flex min-h-0 flex-1">
    {beside && <aside aria-label="ミッション一覧" style={{ width: LIST_WIDTH }} className="scroll-stable shrink-0 overflow-y-auto border-r border-border p-2">
      <button onClick={() => onMission(null)} aria-current={!missionId ? 'page' : undefined}
        className={`mb-2 flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-sm ${!missionId ? 'bg-raised font-medium' : 'hover:bg-raised/60'}`}>
        <Plus className="size-4" aria-hidden />新しいミッション
      </button>
      {list}
    </aside>}
    <div className="scroll-stable min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-5xl p-4 pb-16">
        {error && <p role="alert" className="mb-3 rounded-lg border border-danger/40 bg-danger/10 p-2.5 text-sm text-danger">{error}</p>}
        {missionId ? <>
          {!beside && <button onClick={() => onMission(null)} className="mb-3 flex items-center gap-1 text-sm text-muted hover:text-fg">
            <ArrowLeft className="size-4" aria-hidden />ミッション一覧・新規作成
          </button>}
          {selected
            ? <MissionBoard mission={selected} shell={shell} tabId={tabId} onUpdate={put} onDeleted={() => {
              setMissions((prev) => prev?.filter((m) => m.id !== selected.id) ?? null)
              onMission(null, true)
            }} />
            : <p className="text-sm text-muted">読み込み中…</p>}
        </> : <>
          <CreateMission shell={shell} onCreated={(m) => { put(m); onMission(m.id) }} />
          {!beside && !!missions?.length && <section className="mt-8"><h3 className="mb-2 text-sm font-medium text-muted">進行中・過去のミッション</h3>{list}</section>}
        </>}
      </div>
    </div>
  </div>
}

function CreateMission({ shell, onCreated }: { shell: Shell; onCreated: (mission: Mission) => void }) {
  const [title, setTitle] = useState('')
  const [goal, setGoal] = useState('')
  const [contract, setContract] = useState('')
  const [kind, setKind] = useState<'plan-code-review' | 'verify-fix' | 'research'>('plan-code-review')
  const [useWorktree, setUseWorktree] = useState(false)
  const [coderKey, setCoderKey] = useState('')
  const [reviewerKey, setReviewerKey] = useState('')
  const [selected, setSelected] = useState<Record<string, { role: MissionRole; instruction: string }>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const coders = useMemo(() => modelChoices(shell.executors, 'code'), [shell.executors])
  const reviewers = useMemo(() => modelChoices(shell.executors, 'chat'), [shell.executors])
  const coder = coders.find((c) => c.key === coderKey) ?? coders[0]
  const reviewer = reviewers.find((c) => c.key === reviewerKey) ?? reviewers.find((c) => c.key !== coder?.key) ?? reviewers[0]

  const projects = useMemo(
    () => (shell.projects?.projects ?? []).filter((p) => !copyOf(p.name)).sort((a, b) => a.name.localeCompare(b.name)),
    [shell.projects],
  )
  const chosenNames = Object.keys(selected)

  function toggleProject(name: string) {
    setSelected((prev) => {
      if (prev[name]) {
        const next = { ...prev }
        delete next[name]
        return next
      }
      return { ...prev, [name]: { role: 'implementer', instruction: '' } }
    })
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    if (!title.trim() || !goal.trim() || !chosenNames.length || busy) return
    setBusy(true)
    setError(null)
    try {
      const created = await api.createMission({
        title: title.trim(),
        goal: goal.trim(),
        contract: contract.trim(),
        agents: chosenNames.map((project) => ({
          project,
          role: selected[project].role,
          instruction: selected[project].instruction.trim(),
        })),
        config: {
          kind,
          coder: coder?.target ?? null,
          planner: reviewer?.target ?? coder?.target ?? null,
          evaluator: reviewer?.target ?? null,
          use_worktree: useWorktree,
          approval_mode: shell.config?.approval_default ?? 'auto_edit',
        },
      })
      onCreated(created)
    } catch (caught) {
      setError(errMsg(caught, 'ミッションを作成できませんでした'))
    } finally {
      setBusy(false)
    }
  }

  return <form onSubmit={(e) => { void submit(e) }} className="space-y-5">
    <div>
      <h2 className="flex items-center gap-2 text-lg font-semibold"><Layers className="size-5 text-accent" aria-hidden />複数プロジェクトをまとめて管理</h2>
      <p className="mt-1 text-xs text-muted">共通の契約・ルールを1か所にまとめ、プロジェクトごとのサブエージェントと直接会話・一括実行・独立検証を行えます。</p>
    </div>

    <div className="space-y-3">
      <label className="block text-xs font-medium text-muted">ミッション名
        <input required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="例: 全個人アプリにパスキー認証と共通UIを適用" className={`${field} mt-1 text-fg`} />
      </label>
      <label className="block text-xs font-medium text-muted">全体の目的・ゴール
        <textarea required rows={3} value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="複数リポジトリにまたがって達成したいこと" className={`${field} mt-1 text-fg`} />
      </label>
      <label className="block text-xs font-medium text-muted">全プロジェクト共通の契約・ルール（各サブエージェントへ自動注入）
        <textarea rows={3} value={contract} onChange={(e) => setContract(e.target.value)} placeholder="例: ヘッダー名は X-Irom-Token、/api/health は除外、既存テストと UI ビルドを通すこと" className={`${field} mt-1 font-mono text-xs text-fg`} />
      </label>
    </div>

    <div>
      <h3 className="mb-2 text-sm font-medium">対象プロジェクト（{chosenNames.length}件選択中）</h3>
      <div className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
        {projects.map((p) => {
          const on = !!selected[p.name]
          return <button key={p.name} type="button" onClick={() => toggleProject(p.name)} aria-pressed={on}
            className={`flex items-center justify-between rounded-lg border px-2.5 py-2 text-left text-xs ${on ? 'border-accent bg-accent/10 font-medium text-fg' : 'border-border hover:bg-raised/60'}`}>
            <span className="truncate">{p.name}</span>
            {on && <span className="ml-2 shrink-0 text-accent">✓</span>}
          </button>
        })}
      </div>
      {chosenNames.length > 0 && <div className="mt-3 space-y-2">
        {chosenNames.map((name) => <div key={name} className="rounded-xl border border-border bg-surface p-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-sm">{name}</span>
            <select aria-label={`${name} の役割`} value={selected[name].role}
              onChange={(e) => setSelected((prev) => ({ ...prev, [name]: { ...prev[name], role: e.target.value as MissionRole } }))}
              className="rounded-lg border border-border bg-bg px-2 py-1 text-xs">
              {(Object.keys(ROLE_LABELS) as MissionRole[]).map((r) => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
            </select>
          </div>
          <input value={selected[name].instruction}
            onChange={(e) => setSelected((prev) => ({ ...prev, [name]: { ...prev[name], instruction: e.target.value } }))}
            placeholder={`${shortName(name)} 固有の指示（任意）`} className={`${field} mt-2 text-xs`} />
        </div>)}
      </div>}
    </div>

    <div className="grid gap-3 sm:grid-cols-3">
      <label className="block text-xs text-muted">既定のグラフ方式
        <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)} className={`${field} mt-1 text-fg`}>
          <option value="plan-code-review">計画 → 実装 → レビュー</option>
          <option value="verify-fix">実装して自動チェック</option>
          <option value="research">分担して調査（読み取り専用）</option>
        </select>
      </label>
      <label className="block text-xs text-muted">実装モデル
        <select value={coder?.key ?? ''} onChange={(e) => setCoderKey(e.target.value)} className={`${field} mt-1 text-fg`}>
          {!coders.length && <option value="">モデルなし</option>}
          {coders.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
        </select>
      </label>
      <label className="block text-xs text-muted">レビュー・検証モデル
        <select value={reviewer?.key ?? ''} onChange={(e) => setReviewerKey(e.target.value)} className={`${field} mt-1 text-fg`}>
          {!reviewers.length && <option value="">モデルなし</option>}
          {reviewers.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
        </select>
      </label>
    </div>

    <label className="flex items-center gap-2 text-xs text-muted">
      <input type="checkbox" checked={useWorktree} onChange={(e) => setUseWorktree(e.target.checked)} />
      各プロジェクトで Git 作業コピー（worktree）を使って安全に進める
    </label>

    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    <button type="submit" disabled={busy || !title.trim() || !goal.trim() || !chosenNames.length}
      className="inline-flex items-center gap-2 rounded-xl bg-accent px-5 py-2.5 text-sm font-medium text-accent-fg disabled:opacity-40">
      <Plus className="size-4" aria-hidden />{busy ? '作成中…' : 'ミッションを作成'}
    </button>
  </form>
}

function MissionBoard({ mission, shell, tabId, onUpdate, onDeleted }: {
  mission: Mission; shell: Shell; tabId: string; onUpdate: (m: Mission) => void; onDeleted: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [contractEdit, setContractEdit] = useState(false)
  const [contractDraft, setContractDraft] = useState(mission.contract)
  const [noteText, setNoteText] = useState('')
  const [noteProject, setNoteProject] = useState('')
  const [broadcast, setBroadcast] = useState(true)
  const [adding, setAdding] = useState(false)
  const [newProject, setNewProject] = useState('')
  const [newRole, setNewRole] = useState<MissionRole>('implementer')
  const [newInstruction, setNewInstruction] = useState('')

  useEffect(() => { setContractDraft(mission.contract) }, [mission.id, mission.contract])

  const allProjects = useMemo(
    () => (shell.projects?.projects ?? []).filter((p) => !copyOf(p.name)).map((p) => p.name).sort(),
    [shell.projects],
  )

  async function runAction(fn: () => Promise<void>, fallback: string) {
    setBusy(true)
    setError(null)
    try {
      await fn()
      shell.refreshConversations()
      shell.refreshInbox()
    } catch (caught) {
      setError(errMsg(caught, fallback))
    } finally {
      setBusy(false)
    }
  }

  return <div className="space-y-5">
    <header className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="break-words text-lg font-semibold">{mission.title}</h2>
          <span className="rounded-full border border-border px-2 py-0.5 text-xs text-muted">
            {mission.status === 'active' ? '進行中' : mission.status === 'completed' ? '完了' : 'アーカイブ'}
          </span>
        </div>
        <p className="mt-1 whitespace-pre-wrap text-sm text-muted">{mission.goal}</p>
        <p className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">
          <span>担当: {mission.summary.total}件</span>
          <span className={mission.summary.running ? 'text-accent' : ''}>実行中: {mission.summary.running}</span>
          <span className={mission.summary.waiting ? 'text-warn font-medium' : ''}>判断待ち: {mission.summary.waiting}</span>
          <span className={mission.summary.verified_ok === mission.summary.total && mission.summary.total > 0 ? 'text-ok' : ''}>
            チェック合格: {mission.summary.verified_ok}/{mission.summary.total}
          </span>
          {mission.summary.cost_usd > 0 && <span>合計費用: ${mission.summary.cost_usd.toFixed(4)}</span>}
        </p>
      </div>
      <div className="flex flex-wrap gap-1.5">
        <button disabled={busy} onClick={() => void runAction(async () => {
          const res = await api.launchAllMissionAgents(mission.id)
          onUpdate(res.mission)
          const msg = `開始 ${res.started.length}件` + (res.skipped.length ? ` / スキップ ${res.skipped.length}件` : '') + (res.errors.length ? ` / 失敗 ${res.errors.length}件` : '')
          shell.notify(msg)
          if (res.errors.length) setError(res.errors.map((e) => `${e.project}: ${e.error}`).join('\n'))
        }, '一括実行に失敗しました')} className={primaryBtn}>
          <Play className="size-3.5" aria-hidden />一括実行
        </button>
        <button disabled={busy} onClick={() => void runAction(async () => {
          const res = await api.verifyAllMissionAgents(mission.id)
          onUpdate(res.mission)
          const ok = res.results.filter((r) => r.ok).length
          shell.notify(`一括チェック完了: ${ok}/${res.results.length} 合格`)
        }, '一括チェックに失敗しました')} className={btn}>
          <ShieldCheck className="size-3.5" aria-hidden />一括チェック
        </button>
        {(mission.summary.running > 0 || mission.summary.waiting > 0) && <button disabled={busy} onClick={() => void runAction(async () => {
          const res = await api.cancelAllMission(mission.id)
          onUpdate(res.mission)
          shell.notify(`停止しました（グラフ ${res.cancelled_workflows} / 会話 ${res.cancelled_runs}）`)
        }, '停止できませんでした')} className={`${btn} text-danger`}>
          <Square className="size-3.5" aria-hidden />全停止
        </button>}
        <button disabled={busy} onClick={() => void runAction(async () => { onUpdate(await api.mission(mission.id)) }, '更新できませんでした')} className={btn} title="状態を更新">
          <RefreshCw className="size-3.5" aria-hidden />更新
        </button>
        <button disabled={busy} onClick={() => {
          if (!window.confirm(`ミッション「${mission.title}」を削除しますか？各プロジェクトのファイルや会話履歴は残ります。`)) return
          void runAction(async () => { await api.deleteMission(mission.id); onDeleted() }, '削除できませんでした')
        }} className={`${btn} text-danger`} title="ミッションを削除">
          <Trash2 className="size-3.5" aria-hidden />
        </button>
      </div>
    </header>

    {error && <p role="alert" className="whitespace-pre-wrap rounded-lg border border-danger/40 bg-danger/10 p-2.5 text-sm text-danger">{error}</p>}

    {/* Shared contract & broadcast notes */}
    <section aria-label="共通契約と共有メモ" className="grid gap-4 lg:grid-cols-2">
      <div className="rounded-xl border border-border bg-surface p-3">
        <div className="mb-1.5 flex items-center justify-between">
          <h3 className="text-xs font-semibold text-muted">全プロジェクト共通契約・ルール</h3>
          {!contractEdit
            ? <button onClick={() => setContractEdit(true)} className="text-xs text-accent hover:underline">編集</button>
            : <div className="flex gap-2">
              <button onClick={() => { setContractDraft(mission.contract); setContractEdit(false) }} className="text-xs text-muted">やめる</button>
              <button disabled={busy} onClick={() => void runAction(async () => {
                onUpdate(await api.updateMission(mission.id, { contract: contractDraft }))
                setContractEdit(false)
                shell.notify('共通契約を保存しました')
              }, '保存できませんでした')} className="text-xs font-medium text-accent">保存</button>
            </div>}
        </div>
        {contractEdit
          ? <textarea rows={4} value={contractDraft} onChange={(e) => setContractDraft(e.target.value)} className={`${field} font-mono text-xs`} />
          : <p className="whitespace-pre-wrap break-words font-mono text-xs text-fg">{mission.contract || '（未設定）'}</p>}
      </div>

      <div className="rounded-xl border border-border bg-surface p-3">
        <h3 className="mb-1.5 text-xs font-semibold text-muted">共有メモ・全体ブロードキャスト</h3>
        {mission.shared_notes.length > 0 && <ul className="mb-2 max-h-32 space-y-1 overflow-y-auto text-xs">
          {mission.shared_notes.map((n) => <li key={n.id} className="rounded-lg bg-bg px-2 py-1">
            <span className="font-medium text-accent">[{n.project ? shortName(n.project) : '全体'}]</span>{' '}
            <span className="whitespace-pre-wrap break-words">{n.text}</span>
          </li>)}
        </ul>}
        <form className="space-y-1.5" onSubmit={(e) => {
          e.preventDefault()
          if (!noteText.trim() || busy) return
          void runAction(async () => {
            const res = await api.addMissionNote(mission.id, { text: noteText.trim(), project: noteProject || null, broadcast })
            onUpdate(res.mission)
            setNoteText('')
            shell.notify(broadcast ? `共有メモを追加し、稼働中 ${res.broadcasted.length}件へ送信しました` : '共有メモを追加しました')
          }, '共有メモを追加できませんでした')
        }}>
          <div className="flex gap-1.5">
            <input value={noteText} onChange={(e) => setNoteText(e.target.value)} placeholder="他プロジェクトへ共有する発見・仕様変更" className={`${field} py-1.5 text-xs`} />
            <button disabled={busy || !noteText.trim()} className={primaryBtn}><Send className="size-3.5" aria-hidden />共有</button>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
            <label className="flex items-center gap-1.5">
              <input type="checkbox" checked={broadcast} onChange={(e) => setBroadcast(e.target.checked)} />
              稼働中の全サブエージェントへ途中送信（Steer）
            </label>
            <select aria-label="発信元プロジェクト" value={noteProject} onChange={(e) => setNoteProject(e.target.value)}
              className="rounded border border-border bg-bg px-1.5 py-0.5 text-xs">
              <option value="">全体</option>
              {mission.agents.map((a) => <option key={a.id} value={a.project}>{shortName(a.project)}</option>)}
            </select>
          </div>
        </form>
      </div>
    </section>

    {/* Subagent Matrix */}
    <section aria-label="プロジェクト別サブエージェント" className="space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">サブエージェント（{mission.agents.length}）</h3>
        <button onClick={() => setAdding(!adding)} className={btn}><Plus className="size-3.5" aria-hidden />プロジェクトを追加</button>
      </div>

      {adding && <form className="rounded-xl border border-border bg-surface p-3 space-y-2" onSubmit={(e) => {
        e.preventDefault()
        if (!newProject || busy) return
        void runAction(async () => {
          onUpdate(await api.addMissionAgent(mission.id, { project: newProject, role: newRole, instruction: newInstruction.trim() }))
          setNewProject('')
          setNewInstruction('')
          setAdding(false)
        }, 'サブエージェントを追加できませんでした')
      }}>
        <div className="grid gap-2 sm:grid-cols-2">
          <select required value={newProject} onChange={(e) => setNewProject(e.target.value)} className={field}>
            <option value="">プロジェクトを選択</option>
            {allProjects.map((name) => <option key={name} value={name}>{name}</option>)}
          </select>
          <select value={newRole} onChange={(e) => setNewRole(e.target.value as MissionRole)} className={field}>
            {(Object.keys(ROLE_LABELS) as MissionRole[]).map((r) => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
          </select>
        </div>
        <input value={newInstruction} onChange={(e) => setNewInstruction(e.target.value)} placeholder="このプロジェクト固有の指示（任意）" className={field} />
        <div className="flex justify-end gap-2">
          <button type="button" onClick={() => setAdding(false)} className={btn}>閉じる</button>
          <button type="submit" disabled={busy || !newProject} className={primaryBtn}>追加</button>
        </div>
      </form>}

      <div className="space-y-2.5">
        {mission.agents.map((agent) => <SubagentCard key={agent.id} mission={mission} agent={agent} shell={shell} tabId={tabId}
          busy={busy} runAction={runAction} onUpdate={onUpdate} />)}
      </div>
    </section>
  </div>
}

function SubagentCard({ mission, agent, shell, tabId, busy, runAction, onUpdate }: {
  mission: Mission; agent: MissionAgent; shell: Shell; tabId: string; busy: boolean
  runAction: (fn: () => Promise<void>, fallback: string) => Promise<void>
  onUpdate: (m: Mission) => void
}) {
  const [msg, setMsg] = useState('')
  const [showLog, setShowLog] = useState(false)
  const st = LIVE_STATUS[agent.live_status]
  const verified = agent.last_verify

  async function openOrSendChat(text = '') {
    await runAction(async () => {
      const res = await api.missionAgentChat(mission.id, agent.id, { message: text })
      onUpdate(res.mission)
      if (text) {
        setMsg('')
        const label = res.delivery === 'delivered' ? '実行中のサブエージェントへ途中指示を送りました'
          : res.delivery === 'queued' ? '次のターン用に指示を予約しました' : 'サブエージェントへ指示を送信しました'
        shell.notify(label)
      }
      shell.open({ kind: 'chat', project: agent.project, ref: res.conversation_id }, 'beside', tabId)
    }, 'サブエージェント会話を開けませんでした')
  }

  return <article className="rounded-xl border border-border bg-bg p-3.5">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="font-semibold text-sm">{agent.project}</h4>
          <span className="rounded-md bg-raised px-2 py-0.5 text-xs text-muted">{ROLE_LABELS[agent.role]}</span>
          <span className={`text-xs ${st.tone}`}>{st.text}{agent.workflow_node && agent.live_status === 'running' ? ` · ${agent.workflow_node}` : ''}</span>
          {agent.pending_approvals > 0 && <span className="inline-flex items-center gap-1 rounded-md bg-warn/15 px-1.5 py-0.5 text-xs text-warn">
            <ShieldAlert className="size-3.5" aria-hidden />承認 {agent.pending_approvals}
          </span>}
          {verified && <button type="button" onClick={() => setShowLog(!showLog)}
            className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs ${verified.ok ? 'bg-ok/15 text-ok' : 'bg-danger/15 text-danger'}`}>
            {verified.ok ? <CheckCircle2 className="size-3.5" aria-hidden /> : <XCircle className="size-3.5" aria-hidden />}
            {verified.ok ? 'チェック合格' : 'チェック失敗'}
          </button>}
        </div>
        {agent.instruction && <p className="mt-1 whitespace-pre-wrap break-words text-xs text-muted">{agent.instruction}</p>}
        {agent.workflow_error && <p className="mt-1 text-xs text-danger">{agent.workflow_error}</p>}
      </div>

      <div className="flex flex-wrap gap-1.5">
        <button disabled={busy} onClick={() => void openOrSendChat('')} className={btn} title="右の分割画面でサブエージェントと直接会話">
          <MessageSquare className="size-3.5" aria-hidden />会話（分割）{agent.conversation_messages > 0 && `(${agent.conversation_messages})`}
        </button>
        {agent.workflow_id
          ? <button onClick={() => shell.open({ kind: 'graph', project: agent.project, ref: agent.workflow_id }, 'beside', tabId)} className={btn}>
            <Workflow className="size-3.5" aria-hidden />グラフを開く
          </button>
          : <button disabled={busy} onClick={() => void runAction(async () => {
            const res = await api.launchMissionAgent(mission.id, agent.id)
            onUpdate(res.mission)
            shell.notify(`${shortName(agent.project)} のグラフを開始しました`)
          }, 'グラフを開始できませんでした')} className={btn}>
            <Play className="size-3.5" aria-hidden />グラフ実行
          </button>}
        <button disabled={busy} onClick={() => void runAction(async () => {
          const res = await api.verifyMissionAgent(mission.id, agent.id, { spawn_reviewer: false })
          onUpdate(res.mission)
          setShowLog(!res.verify.ok)
          shell.notify(`${shortName(agent.project)}: ${res.verify.ok ? 'チェック合格' : 'チェック失敗'}`)
        }, 'チェックを実行できませんでした')} className={btn}>
          <ShieldCheck className="size-3.5" aria-hidden />チェック
        </button>
        <button disabled={busy} onClick={() => void runAction(async () => {
          const res = await api.verifyMissionAgent(mission.id, agent.id, { spawn_reviewer: true })
          onUpdate(res.mission)
          if (res.verify_conversation_id) {
            shell.open({ kind: 'chat', project: agent.project, ref: res.verify_conversation_id }, 'beside', tabId)
          }
          shell.notify(res.review_started ? `${shortName(agent.project)} の独立検証AIを開始しました` : '独立検証チャットを開きました')
        }, '独立検証を開始できませんでした')} className={btn} title="テスト実行＋別コンテキストの検証AIで差分レビュー">
          <ShieldAlert className="size-3.5" aria-hidden />独立検証AI
        </button>
        <button disabled={busy} onClick={() => {
          if (!window.confirm(`「${agent.project}」をこのミッションから外しますか？`)) return
          void runAction(async () => { onUpdate(await api.deleteMissionAgent(mission.id, agent.id)) }, '削除できませんでした')
        }} className={`${btn} text-danger`} aria-label={`${agent.project} をミッションから外す`}>
          <Trash2 className="size-3.5" aria-hidden />
        </button>
      </div>
    </div>

    {/* Direct inline instruction / live steering */}
    <form className="mt-2.5 flex gap-1.5" onSubmit={(e) => {
      e.preventDefault()
      if (!msg.trim() || busy) return
      void openOrSendChat(msg.trim())
    }}>
      <input value={msg} onChange={(e) => setMsg(e.target.value)}
        placeholder={agent.active_run ? '実行中のサブエージェントへ途中指示（Steer）を送る…' : 'このサブエージェントへ直接質問・指示を送る…'}
        aria-label={`${agent.project} サブエージェントへの指示`}
        className={`${field} py-1.5 text-xs`} />
      <button type="submit" disabled={busy || !msg.trim()} className={primaryBtn}>
        <Send className="size-3.5" aria-hidden />{agent.active_run ? '途中指示' : '送信'}
      </button>
    </form>

    {showLog && verified && <div className="mt-2 rounded-lg border border-border bg-surface p-2.5 text-xs">
      <p className="font-mono text-muted">コマンド: {verified.command ?? 'なし'} · 終了コード: {verified.exit_code ?? '-'}</p>
      {verified.error_excerpt && <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px]">{verified.error_excerpt}</pre>}
    </div>}
  </article>
}
