/** Global ⌘K / Ctrl+K command & quick-jump palette across apps, projects, conversations, and shared logs. */
import { useEffect, useMemo, useRef, useState } from 'react'
import { BookOpen, FileText, Folder, MessageSquare, Search, Settings, Sparkles, Terminal, X } from 'lucide-react'
import { api, type Conversation, type ProjectList, type SharedLogEntry } from '../api'
import { APPS, type AppId } from './AppShell'
import { useBackClose } from '../backClose'

type Item = {
  id: string
  group: string
  label: string
  hint?: string
  icon: React.ReactNode
  run: () => void
}

export default function CommandPalette({ open, onClose, conversations, projects, onOpenApp, onOpenConversation, onOpenProject, onOpenSettings, onToggleAi, onNewChat }: {
  open: boolean
  onClose: () => void
  conversations: Conversation[]
  projects: ProjectList | null
  onOpenApp: (app: AppId) => void
  onOpenConversation: (id: string) => void
  onOpenProject: (project: string) => void
  onOpenSettings: (() => void) | null
  onToggleAi: () => void
  onNewChat: () => void
}) {
  useBackClose(open, onClose)
  const [query, setQuery] = useState('')
  const [logs, setLogs] = useState<SharedLogEntry[]>([])
  const [active, setActive] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    setQuery('')
    setActive(0)
    window.setTimeout(() => inputRef.current?.focus(), 0)
  }, [open])

  useEffect(() => {
    if (!open) return
    let live = true
    const timer = window.setTimeout(() => {
      api.sharedLog({ q: query, limit: 6 }).then((res) => { if (live) setLogs(res.entries) }).catch(() => {})
    }, query ? 180 : 0)
    return () => { live = false; window.clearTimeout(timer) }
  }, [open, query])

  const items = useMemo<Item[]>(() => {
    const q = query.trim().toLowerCase()
    const match = (text: string) => !q || text.toLowerCase().includes(q)
    const out: Item[] = []

    const actions: Item[] = [
      { id: 'act:ai-drawer', group: 'アクション', label: 'AI パネルを開閉', hint: '今開いている画面の最小文脈で AI に頼む', icon: <Sparkles className="size-4 text-accent" />, run: () => { onClose(); onToggleAi() } },
      { id: 'act:new-chat', group: 'アクション', label: '新しい会話を始める', icon: <MessageSquare className="size-4 text-muted" />, run: () => { onClose(); onNewChat() } },
      ...(onOpenSettings ? [{ id: 'act:settings', group: 'アクション', label: '設定を開く', icon: <Settings className="size-4 text-muted" />, run: () => { onClose(); onOpenSettings() } }] : []),
    ]
    for (const item of actions) if (match(`${item.label} ${item.hint ?? ''}`)) out.push(item)

    for (const app of APPS) {
      if (match(app.label)) {
        out.push({ id: `app:${app.id}`, group: 'アプリ', label: app.label, icon: <app.icon className="size-4 text-muted" />, run: () => { onClose(); onOpenApp(app.id) } })
      }
    }

    for (const proj of projects?.projects ?? []) {
      if (match(proj.name)) {
        out.push({
          id: `proj:${proj.name}`, group: 'プロジェクト（文書・ファイルで開く）', label: proj.name,
          hint: proj.git ? `${proj.git.branch ?? ''}${proj.git.changes ? ` · 変更${proj.git.changes}` : ''}` : 'gitなし',
          icon: <Folder className="size-4 text-muted" />,
          run: () => { onClose(); onOpenProject(proj.name) },
        })
      }
    }

    for (const conv of conversations.filter((c) => !c.hidden).slice(0, 30)) {
      if (match(`${conv.title} ${conv.project ?? ''}`)) {
        out.push({
          id: `conv:${conv.id}`, group: '会話', label: conv.title || '無題の会話',
          hint: conv.project ? `Code · ${conv.project}` : 'Chat',
          icon: conv.mode === 'code' ? <Terminal className="size-4 text-muted" /> : <MessageSquare className="size-4 text-muted" />,
          run: () => { onClose(); onOpenConversation(conv.id) },
        })
      }
    }

    for (const entry of logs) {
      out.push({
        id: `log:${entry.id}`, group: 'サーバー共有ログ', label: entry.title,
        hint: [entry.kind, entry.project, entry.summary].filter(Boolean).join(' · ').slice(0, 90),
        icon: entry.kind === 'note' || entry.kind === 'lesson' || entry.kind === 'decision'
          ? <BookOpen className="size-4 text-muted" /> : <FileText className="size-4 text-muted" />,
        run: () => { onClose(); onOpenApp('today') },
      })
    }

    return out.slice(0, 30)
  }, [query, conversations, projects, logs, onClose, onOpenApp, onOpenConversation, onOpenProject, onOpenSettings, onToggleAi, onNewChat])

  useEffect(() => { setActive(0) }, [query, items.length])

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[80] flex items-start justify-center bg-black/40 p-4 pt-[12vh] backdrop-blur-xs" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label="コマンドパレット"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === 'Escape') { event.preventDefault(); onClose() }
          else if (event.key === 'ArrowDown') { event.preventDefault(); setActive((i) => Math.min(items.length - 1, i + 1)) }
          else if (event.key === 'ArrowUp') { event.preventDefault(); setActive((i) => Math.max(0, i - 1)) }
          else if (event.key === 'Enter' && items[active] && !event.nativeEvent.isComposing) { event.preventDefault(); items[active].run() }
        }}
        className="ui-scale-in flex max-h-[70vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl border border-border bg-bg/95 shadow-2xl backdrop-blur-md">
        <div className="flex items-center gap-2 border-b border-border px-3 py-2.5">
          <Search className="size-4 text-muted" aria-hidden />
          <input
            ref={inputRef}
            aria-label="コマンド・ファイル・会話を検索"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="アプリ・プロジェクト・会話・共有ログを検索…"
            className="min-w-0 flex-1 bg-transparent text-sm outline-none"
          />
          <kbd className="hidden rounded border border-border px-1.5 py-0.5 text-[10px] text-muted sm:inline">Esc</kbd>
          <button onClick={onClose} aria-label="閉じる" className="rounded p-1 text-muted hover:text-fg"><X className="size-4" /></button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-1.5">
          {items.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-muted">一致する項目がありません</p>
          ) : (
            <ul>
              {items.map((item, idx) => (
                <li key={item.id}>
                  <button
                    onMouseEnter={() => setActive(idx)}
                    onClick={item.run}
                    className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm ${idx === active ? 'bg-raised' : 'hover:bg-surface'}`}>
                    <span className="shrink-0">{item.icon}</span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate">{item.label}</span>
                      {item.hint && <span className="block truncate text-xs text-muted">{item.hint}</span>}
                    </span>
                    <span className="shrink-0 text-[11px] text-muted">{item.group}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  )
}
