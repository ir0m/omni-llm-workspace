/** Simple workspace navigation rail (PC) and bottom bar (mobile) focused on AI, Docs, and Settings. */
import { Command, FileText, PanelRight, Plus, Settings, Sparkles, type LucideIcon } from 'lucide-react'

export type AppId = 'ai' | 'docs'

export const APPS: { id: AppId; label: string; icon: LucideIcon; hash: string; shortcut: string }[] = [
  { id: 'ai', label: 'AI', icon: Sparkles, hash: '#/ai', shortcut: 'Alt+1' },
  { id: 'docs', label: '文書', icon: FileText, hash: '#/docs', shortcut: 'Alt+2' },
]

/** Width of the switcher on wide screens, for the panes that keep the content wide enough */
export const RAIL_WIDTH = 64

export function appFromHash(hash = window.location.hash): AppId {
  if (hash === '#/docs') return 'docs'
  return 'ai'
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

type RailEntry = {
  key: string
  label: string
  hint?: string
  icon: LucideIcon
  active?: boolean
  pressed?: boolean
  badge?: number
  ariaLabel?: string
  onClick: () => void
}

/** Calm vertical navigation rail on desktop screens (no hover magnification or zoom). */
export function AppRail({ app, onOpen, waiting, onOpenSettings, onOpenCommand, aiOpen, onToggleAi }: NavProps) {
  const topEntries: RailEntry[] = APPS.map((item) => ({
    key: item.id,
    label: item.label,
    hint: item.shortcut,
    icon: item.icon,
    active: app === item.id,
    badge: item.id === 'ai' ? waiting : 0,
    onClick: () => onOpen(item.id),
  }))

  const bottomEntries: RailEntry[] = [
    ...(onOpenCommand ? [{ key: 'cmdk', label: '検索', hint: '⌘K / Ctrl+K', icon: Command, ariaLabel: 'コマンドパレット', onClick: onOpenCommand }] : []),
    ...(onToggleAi ? [{ key: 'ai-panel', label: 'AI欄', hint: 'Ctrl+.', icon: PanelRight, active: !!aiOpen, pressed: !!aiOpen, ariaLabel: 'AI パネル', onClick: onToggleAi }] : []),
    ...(onOpenSettings ? [{ key: 'settings', label: '設定', icon: Settings, onClick: onOpenSettings }] : []),
  ]

  function renderButton(entry: RailEntry) {
    const Icon = entry.icon
    return (
      <div key={entry.key} className="relative flex w-full items-center justify-center">
        {entry.active && (
          <span className="absolute left-0.5 h-5 w-1 rounded-full bg-accent" aria-hidden />
        )}
        <button
          onClick={entry.onClick}
          aria-current={entry.active && !entry.ariaLabel ? 'page' : undefined}
          aria-pressed={entry.pressed}
          aria-label={entry.ariaLabel}
          title={entry.hint ? `${entry.label}（${entry.hint}）` : entry.label}
          className={`flex w-13 flex-col items-center gap-0.5 rounded-lg py-2 text-[11px] transition-colors ${
            entry.active ? 'bg-raised font-semibold text-fg' : 'text-muted hover:bg-raised/60 hover:text-fg'
          }`}
        >
          <span className="relative">
            <Icon className="size-5" aria-hidden />
            {entry.badge ? <Badge count={entry.badge} /> : null}
          </span>
          {entry.label}
        </button>
      </div>
    )
  }

  return (
    <nav
      aria-label="アプリ"
      style={{ width: RAIL_WIDTH }}
      className="hidden shrink-0 flex-col items-center gap-1 border-r border-border bg-surface py-3 md:flex"
    >
      {topEntries.map(renderButton)}
      <div className="flex-1" />
      {bottomEntries.map(renderButton)}
    </nav>
  )
}

/** Direct mobile bottom bar: AI, new conversation (+), Docs, and Settings — no hidden "More" menu. */
export function BottomNav({ app, onOpen, waiting, onOpenSettings, onCapture }: NavProps & { onCapture: () => void }) {
  const tab = (id: AppId) => {
    const item = APPS.find((entry) => entry.id === id)!
    const active = app === id
    return (
      <button key={id} onClick={() => onOpen(id)} aria-current={active ? 'page' : undefined}
        className={`relative flex flex-1 flex-col items-center gap-0.5 py-2 text-[11px] transition-colors ${active ? 'font-semibold text-fg' : 'text-muted'}`}>
        {active && <span className="absolute top-0 h-0.5 w-8 rounded-full bg-accent" aria-hidden />}
        <span className="relative"><item.icon className="size-5" aria-hidden />{id === 'ai' && <Badge count={waiting} />}</span>
        {item.label}
      </button>
    )
  }
  return (
    <nav aria-label="アプリ" className="shrink-0 border-t border-border bg-surface pb-[env(safe-area-inset-bottom)] md:hidden">
      <div className="flex items-center">
        {tab('ai')}
        <div className="flex flex-1 justify-center py-1">
          <button onClick={onCapture} aria-label="新しい会話" title="新しい会話"
            className="flex size-10 items-center justify-center rounded-full bg-accent text-accent-fg shadow-sm">
            <Plus className="size-5" aria-hidden />
          </button>
        </div>
        {tab('docs')}
        {onOpenSettings && (
          <button onClick={onOpenSettings}
            className="flex flex-1 flex-col items-center gap-0.5 py-2 text-[11px] text-muted hover:text-fg">
            <Settings className="size-5" aria-hidden />
            設定
          </button>
        )}
      </div>
    </nav>
  )
}
