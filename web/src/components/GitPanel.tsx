/** Compact Git management panel: initialize Git, stage/unstage, commit, restore, and inspect history. */
import { useCallback, useEffect, useState } from 'react'
import { Check, GitBranch, GitCommitHorizontal, Plus, RefreshCw, RotateCcw, Undo2 } from 'lucide-react'
import { api, type GitCommit, type ProjectChanges } from '../api'

export default function GitPanel({ project, canEdit, version = 0, onChanged, onSelectFile }: {
  project: string
  canEdit: boolean
  version?: number
  onChanged?: () => void
  onSelectFile?: (path: string) => void
}) {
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

  useEffect(() => { void load() }, [load, version])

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
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-2.5 text-xs">
      <div className="mb-2 flex items-center gap-1.5">
        <GitBranch className="size-3.5 text-muted" />
        <span className="font-medium">Git 管理</span>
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
            className="w-full rounded border border-border bg-bg px-2 py-1 text-xs" />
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

      {(['staged', 'unstaged', 'untracked'] as const).map((stage) => {
        const list = changes[stage]
        if (!list.length) return null
        const title = stage === 'staged' ? 'ステージ済み' : stage === 'unstaged' ? '未ステージ' : '未追跡'
        return (
          <div key={stage} className="mb-2.5">
            <p className="mb-1 text-[11px] font-medium text-muted">{title}（{list.length}）</p>
            <ul className="space-y-0.5">
              {list.map((item) => (
                <li key={`${stage}:${item.path}`} className="flex items-center gap-1 rounded px-1.5 py-1 hover:bg-raised/60">
                  <span className="w-4 shrink-0 text-center font-mono text-[10px] text-accent">{item.status}</span>
                  <button onClick={() => onSelectFile?.(item.path)} className="min-w-0 flex-1 truncate text-left" title={item.path}>{item.path}</button>
                  {canEdit && stage === 'staged' && (
                    <button disabled={busy} onClick={() => void act(() => api.gitUnstage(project, [item.path]))} title="ステージ解除" className="p-0.5 text-muted hover:text-fg">
                      <Undo2 className="size-3" />
                    </button>
                  )}
                  {canEdit && stage !== 'staged' && (
                    <button disabled={busy} onClick={() => void act(() => api.gitStage(project, [item.path]))} title="ステージ" className="p-0.5 text-muted hover:text-fg">
                      <Plus className="size-3" />
                    </button>
                  )}
                  {canEdit && stage === 'unstaged' && (
                    <button disabled={busy} onClick={() => { if (window.confirm(`${item.path} の未コミット変更を元に戻しますか？`)) void act(() => api.gitRestore(project, item.path)) }}
                      title="変更を戻す" className="p-0.5 text-muted hover:text-danger">
                      <RotateCcw className="size-3" />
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
    </div>
  )
}
