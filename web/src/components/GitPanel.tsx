/** The changes of a project: diffs, stage/unstage, commit, restore, and history. */
import { useCallback, useEffect, useState } from 'react'
import { ArrowLeft, Check, ExternalLink, GitBranch, GitCommitHorizontal, Plus, RefreshCw, RotateCcw, Undo2 } from 'lucide-react'
import DiffView from './DiffView'
import { api, type ChangeStage, type FileDiff, type GitCommit, type ProjectChanges } from '../api'

const STATUS: Record<string, string> = { A: '追加', M: '変更', D: '削除', R: '改名', C: 'コピー', U: '競合', T: '種類変更', '?': '未追跡' }

export default function GitPanel({ project, canEdit, wide, visible, onChanged, onOpenFile }: {
  project: string
  canEdit: boolean
  /** Room for the list and the diff side by side */
  wide: boolean
  visible: boolean
  onChanged?: () => void
  onOpenFile: (path: string) => void
}) {
  const [selected, setSelected] = useState<{ path: string; stage: ChangeStage } | null>(null)
  const [diff, setDiff] = useState<FileDiff | null>(null)
  const [diffError, setDiffError] = useState<string | null>(null)
  const [changes, setChanges] = useState<ProjectChanges | null>(null)
  const [commits, setCommits] = useState<GitCommit[]>([])
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const [ch, lg] = await Promise.all([api.changes(project), api.gitLog(project, 15)])
      setChanges(ch)
      setCommits(lg.commits)
      setError(null)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Git 状態を読み込めませんでした')
    }
  }, [project])

  // Agents and shells change files too: read again whenever this view is looked at
  useEffect(() => {
    if (!visible) return
    void load()
    const focus = () => { void load() }
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [load, visible])

  // A file that was staged or unstaged moves to the other list: its diff follows it
  const stage = !selected || !changes ? selected?.stage
    : changes[selected.stage].some((item) => item.path === selected.path) ? selected.stage
    : (['unstaged', 'staged', 'untracked'] as const).find((key) => changes[key].some((item) => item.path === selected.path))
  useEffect(() => {
    if (!selected) return
    if (!stage) { setSelected(null); setDiff(null); return }  // committed or restored
    let current = true
    setDiffError(null)
    api.diff(project, selected.path, stage).then((data) => { if (current) setDiff(data) })
      .catch((caught) => { if (current) { setDiff(null); setDiffError(caught instanceof Error ? caught.message : '差分を読み込めませんでした') } })
    return () => { current = false }
  }, [project, selected, stage, changes])

  async function act(fn: () => Promise<unknown>, okMsg?: string) {
    setBusy(true); setError(null); setNotice(null)
    try {
      await fn()
      if (okMsg) setNotice(okMsg)
      await load()
      onChanged?.()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Git 操作に失敗しました')
    } finally {
      setBusy(false)
    }
  }

  if (!changes) return <p className="p-3 text-xs text-muted">{error ?? '読み込み中…'}</p>

  if (!changes.is_git) {
    return (
      <div className="space-y-2 p-3 text-xs">
        <p className="text-muted">このプロジェクトはまだ Git 管理されていません。</p>
        {error && <p role="alert" className="text-danger">{error}</p>}
        <button disabled={!canEdit || busy} onClick={() => void act(() => api.gitInit(project, true, true), 'Git 管理を開始しました')}
          className="flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-accent-fg disabled:opacity-40">
          <GitBranch className="size-3.5" />Git 管理を開始（.gitignore + 初回コミット）
        </button>
      </div>
    )
  }

  const totalPending = changes.unstaged.length + changes.untracked.length

  return (
    <div className="flex min-h-0 flex-1">
    {(wide || !selected) && <div className={`flex min-h-0 flex-col overflow-y-auto p-3 text-[13px] ${wide ? 'w-80 shrink-0 border-r border-border' : 'w-full'}`}>
      <div className="mb-2 flex items-center gap-1.5">
        <GitBranch className="size-3.5 text-muted" />
        <span className="font-medium">変更とコミット</span>
        <button onClick={() => void load()} aria-label="Git 状態を更新" className="ml-auto rounded p-1 text-muted hover:text-fg">
          <RefreshCw className="size-3.5" />
        </button>
      </div>
      {error && <p role="alert" className="mb-2 rounded border border-danger/40 p-1.5 text-danger">{error}</p>}
      {notice && <p role="status" className="mb-2 flex items-center gap-1 text-ok"><Check className="size-3.5" />{notice}</p>}

      {canEdit && (
        <form onSubmit={(e) => { e.preventDefault(); if (message.trim()) void act(() => api.gitCommit(project, message.trim()), 'コミットしました').then(() => setMessage('')) }}
          className="mb-3 space-y-1.5 rounded-lg border border-border bg-surface p-2">
          <input value={message} onChange={(e) => setMessage(e.target.value)} aria-label="コミットメッセージ"
            placeholder="コミットメッセージ（例: Add notes for lecture 3）"
            className="w-full rounded border border-border bg-bg px-2 py-1.5 text-[13px]" />
          <div className="flex items-center gap-1.5">
            {totalPending > 0 && (
              <button type="button" disabled={busy} onClick={() => void act(() => api.gitStage(project, null))}
                className="rounded border border-border px-2 py-1 hover:bg-raised disabled:opacity-40">すべてステージ</button>
            )}
            <button type="submit" disabled={busy || !message.trim() || changes.staged.length === 0}
              className="ml-auto flex items-center gap-1 rounded bg-accent px-2.5 py-1 text-accent-fg disabled:opacity-40">
              <GitCommitHorizontal className="size-3.5" />コミット（{changes.staged.length}）
            </button>
          </div>
        </form>
      )}

      {(['staged', 'unstaged', 'untracked'] as const).map((key) => {
        const list = changes[key]
        if (!list.length) return null
        const title = key === 'staged' ? 'ステージ済み' : key === 'unstaged' ? '未ステージ' : '未追跡'
        return (
          <div key={key} className="mb-2.5">
            <p className="mb-1 text-[11px] font-medium text-muted">{title}（{list.length}）</p>
            <ul className="space-y-0.5">
              {list.map((item) => (
                <li key={`${key}:${item.path}`} className={`flex items-center gap-1 rounded px-1.5 py-1 ${selected?.path === item.path && stage === key ? 'bg-raised' : 'hover:bg-raised/60'}`}>
                  <span className="w-10 shrink-0 text-[11px] text-accent">{STATUS[item.status] ?? item.status}</span>
                  <button onClick={() => setSelected({ path: item.path, stage: key })} className="min-w-0 flex-1 truncate text-left" title={item.path}>{item.path}</button>
                  {canEdit && key === 'staged' && (
                    <button disabled={busy} onClick={() => void act(() => api.gitUnstage(project, [item.path]))} title="ステージ解除" aria-label={`${item.path} のステージを解除`} className="p-1 text-muted hover:text-fg">
                      <Undo2 className="size-3.5" />
                    </button>
                  )}
                  {canEdit && key !== 'staged' && (
                    <button disabled={busy} onClick={() => void act(() => api.gitStage(project, [item.path]))} title="ステージ" aria-label={`${item.path} をステージ`} className="p-1 text-muted hover:text-fg">
                      <Plus className="size-3.5" />
                    </button>
                  )}
                  {canEdit && key === 'unstaged' && (
                    <button disabled={busy} onClick={() => { if (window.confirm(`${item.path} の未コミット変更を元に戻しますか？`)) void act(() => api.gitRestore(project, item.path)) }}
                      title="変更を戻す" aria-label={`${item.path} の変更を戻す`} className="p-1 text-muted hover:text-danger">
                      <RotateCcw className="size-3.5" />
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )
      })}

      {changes.staged.length === 0 && totalPending === 0 && <p className="mb-3 text-muted">未コミットの変更はありません</p>}

      {commits.length > 0 && (
        <div className="mt-1 border-t border-border pt-2">
          <p className="mb-1 text-[11px] font-medium text-muted">最近のコミット</p>
          <ul className="space-y-1">
            {commits.map((c) => (
              <li key={c.hash} className="flex items-baseline gap-1.5">
                <span className="shrink-0 font-mono text-[10px] text-accent">{c.short}</span>
                <span className="min-w-0 flex-1 truncate" title={c.subject}>{c.subject}</span>
                <span className="shrink-0 text-[10px] text-muted">{new Date(c.at).toLocaleDateString('ja-JP', { month: 'numeric', day: 'numeric' })}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>}
    {(wide || selected) && <section aria-label="差分" className="flex min-h-0 min-w-0 flex-1 flex-col">
      {selected ? <>
        <div className="flex items-center gap-2 border-b border-border px-3 py-2 text-xs">
          {!wide && <button onClick={() => setSelected(null)} aria-label="変更の一覧へ戻る" className="shrink-0 rounded p-1 text-muted hover:text-fg"><ArrowLeft className="size-4" aria-hidden /></button>}
          <span className="min-w-0 flex-1 break-all">{selected.path}</span>
          <button onClick={() => onOpenFile(selected.path)} className="flex shrink-0 items-center gap-1 rounded-lg border border-border px-2 py-1 text-muted hover:text-accent"><ExternalLink className="size-3.5" aria-hidden />ファイルで開く</button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto" tabIndex={0} aria-label="差分の内容">
          {diffError && <p role="alert" className="p-4 text-sm text-danger">{diffError}</p>}
          {!diff && !diffError && <p className="p-4 text-sm text-muted">読み込み中…</p>}
          {diff && <DiffView diff={diff} />}
        </div>
      </> : <p className="m-auto p-6 text-sm text-muted">ファイルを選ぶと差分を表示します</p>}
    </section>}
    </div>
  )
}
