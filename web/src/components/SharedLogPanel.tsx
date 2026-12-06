/** Server-wide shared activity & knowledge log panel (shown on Today so every session shares lessons/runs). */
import { useCallback, useEffect, useState } from 'react'
import { BookOpen, Check, Copy, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { api, type ProjectList, type SharedLogEntry } from '../api'
import { copyText } from '../clipboard'

const KIND_LABEL: Record<SharedLogEntry['kind'], string> = {
  run: 'AI実行', script: 'スクリプト', git: 'Git', note: 'メモ', decision: '判断', lesson: '学び',
}
const MANUAL = new Set(['note', 'decision', 'lesson'])

export default function SharedLogPanel({ projects }: { projects: ProjectList | null }) {
  const [entries, setEntries] = useState<SharedLogEntry[]>([])
  const [digest, setDigest] = useState('')
  const [filter, setFilter] = useState<string>('')
  const [adding, setAdding] = useState(false)
  const [kind, setKind] = useState<'lesson' | 'decision' | 'note'>('lesson')
  const [title, setTitle] = useState('')
  const [summary, setSummary] = useState('')
  const [project, setProject] = useState('')
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(() => {
    api.sharedLog({ kind: filter || undefined, limit: 12 })
      .then((res) => { setEntries(res.entries); setDigest(res.digest); setError(null) })
      .catch((caught) => setError(caught instanceof Error ? caught.message : '読み込めませんでした'))
  }, [filter])

  useEffect(load, [load])

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    if (!title.trim()) return
    try {
      await api.addSharedLog({ kind, title: title.trim(), summary: summary.trim(), project: project || null })
      setTitle(''); setSummary(''); setAdding(false)
      load()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '保存できませんでした')
    }
  }

  async function remove(id: string) {
    try {
      await api.deleteSharedLog(id)
      load()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '削除できませんでした')
    }
  }

  return (
    <section className="mb-5" aria-label="サーバー共有ログ">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-muted">
          <BookOpen className="size-4" aria-hidden />サーバー共有ログ・知見
        </h2>
        <div className="ml-auto flex items-center gap-1 text-xs">
          <select aria-label="ログ種別で絞り込み" value={filter} onChange={(e) => setFilter(e.target.value)}
            className="rounded-lg border border-border bg-bg px-2 py-1 text-xs">
            <option value="">すべて</option>
            <option value="lesson">学び</option>
            <option value="decision">判断</option>
            <option value="note">メモ</option>
            <option value="run">AI実行</option>
            <option value="script">スクリプト</option>
            <option value="git">Git</option>
          </select>
          <button onClick={() => void copyText(digest).then((ok) => { if (ok) { setCopied(true); window.setTimeout(() => setCopied(false), 1500) } })}
            title="省トークン要約をコピー" aria-label="共有ログの要約をコピー"
            className="rounded-lg border border-border p-1.5 text-muted hover:text-fg">
            {copied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
          </button>
          <button onClick={() => setAdding((v) => !v)} aria-label="知見を追加" title="知見・メモを追加"
            className="rounded-lg border border-border p-1.5 text-muted hover:text-fg">
            <Plus className="size-3.5" />
          </button>
          <button onClick={load} aria-label="共有ログを更新" title="更新"
            className="rounded-lg border border-border p-1.5 text-muted hover:text-fg">
            <RefreshCw className="size-3.5" />
          </button>
        </div>
      </div>

      {error && <p role="alert" className="mb-2 text-xs text-danger">{error}</p>}

      {adding && (
        <form onSubmit={submit} className="mb-2 space-y-2 rounded-xl border border-border bg-surface p-3 text-xs">
          <div className="flex flex-wrap gap-2">
            <select aria-label="種別" value={kind} onChange={(e) => setKind(e.target.value as 'lesson' | 'decision' | 'note')}
              className="rounded-lg border border-border bg-bg px-2 py-1">
              <option value="lesson">学び</option>
              <option value="decision">判断</option>
              <option value="note">メモ</option>
            </select>
            <select aria-label="対象プロジェクト" value={project} onChange={(e) => setProject(e.target.value)}
              className="rounded-lg border border-border bg-bg px-2 py-1">
              <option value="">サーバー全体</option>
              {projects?.projects.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}
            </select>
          </div>
          <input required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="見出し（例: PDF は1ページずつ抽出して渡す）"
            className="w-full rounded-lg border border-border bg-bg px-2.5 py-1.5 text-sm" />
          <textarea rows={2} value={summary} onChange={(e) => setSummary(e.target.value)} placeholder="詳細・理由・次回の手順（任意）"
            className="w-full resize-none rounded-lg border border-border bg-bg px-2.5 py-1.5 text-sm" />
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setAdding(false)} className="px-2 py-1 text-muted">やめる</button>
            <button type="submit" className="rounded-lg bg-accent px-3 py-1 text-accent-fg">記録</button>
          </div>
        </form>
      )}

      <div className="overflow-hidden rounded-xl border border-border">
        {entries.length === 0 ? (
          <p className="px-3 py-3 text-sm text-muted">共有ログはまだありません（AI 実行・スクリプト実行・Git 操作・知見メモが自動で集まります）</p>
        ) : (
          <ul className="divide-y divide-border text-sm">
            {entries.map((entry) => (
              <li key={entry.id} className="flex items-start gap-2.5 px-3 py-2">
                <span className="mt-0.5 shrink-0 rounded bg-raised px-1.5 py-0.5 text-[10px] text-muted">{KIND_LABEL[entry.kind]}</span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className="font-medium">{entry.title}</span>
                    {entry.project && <span className="text-xs text-accent">{entry.project}</span>}
                    <span className="text-[11px] text-muted">{new Date(entry.at).toLocaleString('ja-JP', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</span>
                  </div>
                  {entry.summary && <p className="mt-0.5 break-words text-xs text-muted">{entry.summary}</p>}
                </div>
                {MANUAL.has(entry.kind) && (
                  <button onClick={() => void remove(entry.id)} aria-label="記録を削除" className="shrink-0 rounded p-1 text-muted hover:text-danger">
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}
