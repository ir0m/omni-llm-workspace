/** The frame every app shares: the switcher on the left of wide screens, the menu at the bottom of phones,
 * and the screen shown for apps that are still to come. */
import { useState } from 'react'
import { CalendarDays, Command, Ellipsis, FileText, Inbox, PanelRight, Plus, Settings, Sparkles, Sun, type LucideIcon } from 'lucide-react'
import { useBackClose } from '../backClose'

export type AppId = 'today' | 'ai' | 'docs' | 'calendar' | 'messages'

export const APPS: { id: AppId; label: string; icon: LucideIcon; hash: string }[] = [
  { id: 'today', label: '今日', icon: Sun, hash: '#/today' },
  { id: 'ai', label: 'AI', icon: Sparkles, hash: '#/ai' },
  { id: 'docs', label: '文書', icon: FileText, hash: '#/docs' },
  { id: 'calendar', label: '予定', icon: CalendarDays, hash: '#/calendar' },
  { id: 'messages', label: '連絡', icon: Inbox, hash: '#/messages' },
]

/** Width of the switcher on wide screens, for the panes that keep the content wide enough */
export const RAIL_WIDTH = 64

export function appFromHash(hash = window.location.hash): AppId {
  if (hash.startsWith('#/c/') || hash === '#/ai') return 'ai'
  return APPS.find((app) => app.hash === hash)?.id ?? 'today'
}

function Badge({ count }: { count: number }) {
  if (!count) return null
  return <span className="absolute -right-1.5 -top-1 min-w-4 rounded-full bg-danger px-1 text-center text-[10px] font-semibold leading-4 text-white"
    aria-label={`判断待ち ${count}件`}>{count > 99 ? '99+' : count}</span>
}

type NavProps = {
  app: AppId
  onOpen: (app: AppId) => void
  waiting: number
  onOpenSettings: (() => void) | null
  onOpenCommand?: () => void
  aiOpen?: boolean
  onToggleAi?: () => void
}

export function AppRail({ app, onOpen, waiting, onOpenSettings, onOpenCommand, aiOpen, onToggleAi }: NavProps) {
  return (
    <nav aria-label="アプリ" style={{ width: RAIL_WIDTH }}
      className="hidden shrink-0 flex-col items-center gap-1 border-r border-border bg-surface py-3 md:flex">
      {APPS.map((item) => (
        <button key={item.id} onClick={() => onOpen(item.id)} aria-current={app === item.id ? 'page' : undefined} title={item.label}
          className={`flex w-14 flex-col items-center gap-0.5 rounded-xl py-2 text-[11px] ${app === item.id ? 'bg-raised font-semibold text-fg' : 'text-muted hover:text-fg'}`}>
          <span className="relative"><item.icon className="size-5" aria-hidden />{item.id === 'today' && <Badge count={waiting} />}</span>
          {item.label}
        </button>
      ))}
      <div className="flex-1" />
      {onOpenCommand && <button onClick={onOpenCommand} title="コマンド・検索（⌘K / Ctrl+K）" aria-label="コマンドパレット"
        className="flex w-14 flex-col items-center gap-0.5 rounded-xl py-2 text-[11px] text-muted hover:text-fg">
        <Command className="size-5" aria-hidden />⌘K
      </button>}
      {onToggleAi && <button onClick={onToggleAi} aria-pressed={aiOpen} title="AI パネルを開閉" aria-label="AI パネル"
        className={`flex w-14 flex-col items-center gap-0.5 rounded-xl py-2 text-[11px] ${aiOpen ? 'bg-accent/15 font-semibold text-accent' : 'text-muted hover:text-fg'}`}>
        <PanelRight className="size-5" aria-hidden />AI欄
      </button>}
      {onOpenSettings && <button onClick={onOpenSettings} title="設定"
        className="flex w-14 flex-col items-center gap-0.5 rounded-xl py-2 text-[11px] text-muted hover:text-fg">
        <Settings className="size-5" aria-hidden />設定
      </button>}
    </nav>
  )
}

export function BottomNav({ app, onOpen, waiting, onOpenSettings, onOpenCommand, onToggleAi, onCapture }: NavProps & { onCapture: () => void }) {
  const [more, setMore] = useState(false)
  useBackClose(more, () => setMore(false))
  const tab = (id: AppId) => {
    const item = APPS.find((entry) => entry.id === id)!
    return (
      <button key={id} onClick={() => onOpen(id)} aria-current={app === id ? 'page' : undefined}
        className={`flex flex-1 flex-col items-center gap-0.5 py-1.5 text-[11px] ${app === id ? 'font-semibold text-fg' : 'text-muted'}`}>
        <span className="relative"><item.icon className="size-5" aria-hidden />{id === 'today' && <Badge count={waiting} />}</span>
        {item.label}
      </button>
    )
  }
  const inMore = app === 'calendar' || app === 'messages'
  return (
    <nav aria-label="アプリ" className="relative shrink-0 border-t border-border bg-surface pb-[env(safe-area-inset-bottom)] md:hidden">
      {more && <>
        <div className="fixed inset-0 z-30" onClick={() => setMore(false)} aria-hidden />
        <div role="menu" aria-label="その他のアプリ" className="absolute bottom-full right-2 z-40 mb-2 w-44 rounded-xl border border-border bg-bg py-1 text-sm shadow-lg">
          {APPS.filter((item) => item.id === 'calendar' || item.id === 'messages').map((item) => (
            <button key={item.id} role="menuitem" onClick={() => { setMore(false); onOpen(item.id) }}
              className="flex w-full items-center gap-2 px-3 py-2.5 text-left hover:bg-raised">
              <item.icon className="size-4 text-muted" aria-hidden />{item.label}
            </button>
          ))}
          {onOpenCommand && <button role="menuitem" onClick={() => { setMore(false); onOpenCommand() }}
            className="flex w-full items-center gap-2 px-3 py-2.5 text-left hover:bg-raised">
            <Command className="size-4 text-muted" aria-hidden />検索・コマンド
          </button>}
          {onToggleAi && <button role="menuitem" onClick={() => { setMore(false); onToggleAi() }}
            className="flex w-full items-center gap-2 px-3 py-2.5 text-left hover:bg-raised">
            <PanelRight className="size-4 text-muted" aria-hidden />AI パネル
          </button>}
          {onOpenSettings && <button role="menuitem" onClick={() => { setMore(false); onOpenSettings() }}
            className="flex w-full items-center gap-2 px-3 py-2.5 text-left hover:bg-raised">
            <Settings className="size-4 text-muted" aria-hidden />設定
          </button>}
        </div>
      </>}
      <div className="flex items-end">
        {tab('today')}
        {tab('ai')}
        <div className="flex flex-1 justify-center">
          <button onClick={onCapture} aria-label="入れる（新しい会話）" title="入れる"
            className="-mt-3 flex size-12 items-center justify-center rounded-full bg-accent text-accent-fg shadow-md">
            <Plus className="size-6" aria-hidden />
          </button>
        </div>
        {tab('docs')}
        <button onClick={() => setMore((value) => !value)} aria-expanded={more} aria-haspopup="menu"
          className={`flex flex-1 flex-col items-center gap-0.5 py-1.5 text-[11px] ${inMore ? 'font-semibold text-fg' : 'text-muted'}`}>
          <Ellipsis className="size-5" aria-hidden />その他
        </button>
      </div>
    </nav>
  )
}

export function MessagesPreview() {
  return <main className="mx-auto w-full max-w-3xl px-5 py-8 md:px-8 md:py-14">
    <h1 className="mb-4 text-3xl font-semibold">連絡</h1>
    <p className="text-muted">メール・チャット・SNS の通知をまとめる受信箱を準備しています。</p>
  </main>
}
