/** Today: what needs a decision, what is being worked on, quick navigation cards, and today's schedule. */
import { ArrowUpRight, Bot, Calendar, CircleCheck, FileText, Plus, LoaderCircle, MessageSquare, ShieldAlert, type LucideIcon } from 'lucide-react'
import type { Conversation, Inbox, InboxApproval } from '../api'
import type { AppId } from './AppShell'

const KIND_LABEL: Record<string, string> = {
  execute: 'コマンドの実行', edit: 'ファイルの編集', delete: '削除', move: '移動', plan: '計画の承認', mcp: 'ツールの使用',
  fetch: 'ページの取得', read: '読み取り', search: '検索',
}

function approvalText(item: InboxApproval): string {
  if (item.kind === 'plan') return '計画を確認して、実装を承認してください'
  if (item.command) return item.command
  return item.paths[0] ?? item.title
}

function Section({ title, icon: Icon, count, children }: { title: string; icon: LucideIcon; count?: number; children: React.ReactNode }) {
  return (
    <section className="mb-5" aria-label={title}>
      <h2 className="mb-2 flex items-center gap-2 text-sm font-semibold text-muted">
        <Icon className="size-4" aria-hidden />{title}
        {count !== undefined && count > 0 && <span className="rounded-full bg-raised px-2 text-xs text-fg">{count}</span>}
      </h2>
      <div className="overflow-hidden rounded-xl border border-border">{children}</div>
    </section>
  )
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="px-3 py-3 text-sm text-muted">{children}</p>
}

const rowClass = 'flex w-full items-start gap-3 border-b border-border px-3 py-2.5 text-left transition-colors last:border-b-0 hover:bg-surface'

export default function TodayView({ inbox, conversations, onOpenConversation, onCapture, onOpenApp, offline, children }: {
  inbox: Inbox | null
  conversations: Conversation[]
  onOpenConversation: (id: string) => void
  onCapture: () => void
  onOpenApp?: (app: AppId) => void
  children: React.ReactNode
  offline: boolean
}) {
  const today = new Intl.DateTimeFormat('ja-JP', { month: 'long', day: 'numeric', weekday: 'short' }).format(new Date())
  const recent = [...conversations].filter((item) => !item.hidden).sort((a, b) => b.updated_at - a.updated_at).slice(0, 5)
  const approvals = inbox?.approvals ?? []
  const working = inbox?.working ?? []
  const quickLinks: { app: AppId; label: string; desc: string; icon: LucideIcon }[] = [
    { app: 'ai', label: 'AI', desc: '会話・Code・CLI実行', icon: Bot },
    { app: 'docs', label: '文書', desc: 'ノート・PDF・手書き・Git', icon: FileText },
    { app: 'calendar', label: '予定', desc: 'スケジュールとToDo', icon: Calendar },
  ]
  return (
    <main className="flex min-w-0 flex-1 flex-col overflow-y-auto">
      <div className="mx-auto w-full max-w-3xl px-5 py-8 md:px-8 md:py-14">
        <header className="mb-6 flex items-center justify-between gap-4">
          <div><p className="mb-1 text-sm text-muted">{today}</p><h1 className="text-3xl font-semibold">今日</h1></div>
          <button onClick={onCapture} className="ui-pop hidden items-center gap-1.5 rounded-xl bg-accent px-3.5 py-2 text-sm font-medium text-accent-fg shadow-sm md:flex">
            <Plus className="size-4" aria-hidden />新しい会話
          </button>
        </header>

        {onOpenApp && (
          <div className="mb-6 grid grid-cols-3 gap-2.5" aria-label="クイック移動">
            {quickLinks.map(({ app, label, desc, icon: Icon }) => (
              <button
                key={app}
                type="button"
                onClick={() => onOpenApp(app)}
                className="ui-card group flex flex-col gap-1 rounded-xl border border-border bg-bg p-3 text-left hover:border-accent/40 hover:bg-surface/80"
              >
                <div className="flex items-center justify-between">
                  <span className="flex size-8 items-center justify-center rounded-lg bg-surface text-accent transition-transform duration-200 group-hover:scale-110">
                    <Icon className="size-4" aria-hidden />
                  </span>
                  <ArrowUpRight className="size-3.5 text-muted opacity-0 transition-opacity group-hover:opacity-100" aria-hidden />
                </div>
                <span className="text-sm font-medium">{label}</span>
                <span className="hidden text-[11px] text-muted sm:block">{desc}</span>
              </button>
            ))}
          </div>
        )}

        <Section title="判断待ち" icon={ShieldAlert} count={approvals.length}>
          {offline ? <Empty>接続を確認しています。自動で再取得します。</Empty> : inbox === null ? <Empty>読み込み中…</Empty>
            : approvals.length === 0 ? <p className="flex items-center gap-2 px-3 py-3 text-sm text-muted"><CircleCheck className="size-4 text-ok" aria-hidden />判断待ちはありません</p>
            : approvals.map((item) => (
              <button key={item.request_id} className={rowClass} onClick={() => onOpenConversation(item.conversation_id)}>
                <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block text-xs text-muted">{KIND_LABEL[item.kind] ?? '操作'}{item.outside_project ? '（プロジェクトの外）' : ''}</span>
                  <span className={`block truncate ${item.command ? 'font-mono text-sm' : ''}`}>{approvalText(item)}</span>
                  <span className="block truncate text-xs text-muted">{item.conversation_title || '無題の会話'}{item.project ? ` · ${item.project}` : ''}</span>
                </span>
                <span className="shrink-0 self-center text-xs text-accent">開いて判断</span>
              </button>
            ))}
        </Section>

        {working.length > 0 && <Section title="作業中" icon={LoaderCircle} count={working.length}>
          {working.map((item) => (
            <button key={item.run_id} className={rowClass} onClick={() => onOpenConversation(item.conversation_id)}>
              <LoaderCircle className="mt-0.5 size-4 shrink-0 animate-spin text-accent" aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="block truncate">{item.conversation_title || '無題の会話'}</span>
                <span className="block truncate text-xs text-muted">{item.mode === 'code' ? 'Code' : 'Chat'}{item.project ? ` · ${item.project}` : ''}</span>
              </span>
            </button>
          ))}
        </Section>}

        {children}

        <Section title="最近の会話" icon={MessageSquare}>
          {recent.length === 0 ? <Empty>まだ会話はありません</Empty> : recent.map((item) => (
            <button key={item.id} className={rowClass} onClick={() => onOpenConversation(item.id)}>
              <MessageSquare className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="block truncate">{item.title || '無題の会話'}</span>
                <span className="block truncate text-xs text-muted">{item.mode === 'code' ? 'Code' : 'Chat'}{item.project ? ` · ${item.project}` : ''}</span>
              </span>
              {item.active_run && <LoaderCircle className="size-4 shrink-0 animate-spin text-accent" aria-label="応答中" />}
            </button>
          ))}
        </Section>
      </div>
    </main>
  )
}
