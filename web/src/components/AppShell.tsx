/** The macOS-inspired Dock rail & mobile bottom navigation shared across the 4 primary workspace screens. */
import { useRef, useState } from 'react'
import { CalendarDays, Command, Ellipsis, FileText, PanelRight, Plus, Settings, Sparkles, Sun, type LucideIcon } from 'lucide-react'
import { useBackClose } from '../backClose'

export type AppId = 'today' | 'ai' | 'docs' | 'calendar'

export const APPS: { id: AppId; label: string; icon: LucideIcon; hash: string; shortcut: string }[] = [
  { id: 'today', label: '今日', icon: Sun, hash: '#/today', shortcut: 'Alt+1' },
  { id: 'ai', label: 'AI', icon: Sparkles, hash: '#/ai', shortcut: 'Alt+2' },
  { id: 'docs', label: '文書', icon: FileText, hash: '#/docs', shortcut: 'Alt+3' },
  { id: 'calendar', label: '予定', icon: CalendarDays, hash: '#/calendar', shortcut: 'Alt+4' },
]

/** Width of the switcher on wide screens, for the panes that keep the content wide enough */
export const RAIL_WIDTH = 68

export function appFromHash(hash = window.location.hash): AppId {
  if (hash.startsWith('#/c/') || hash === '#/ai') return 'ai'
  return APPS.find((app) => app.hash === hash)?.id ?? 'today'
}

function Badge({ count }: { count: number }) {
  if (!count) return null
  return <span className="absolute -right-1.5 -top-1 min-w-4 rounded-full bg-danger px-1 text-center text-[10px] font-semibold leading-4 text-white shadow-sm"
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

type DockEntry = {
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

/** macOS Dock-style Gaussian magnification along the vertical rail on fine-pointer hover. */
export function AppRail({ app, onOpen, waiting, onOpenSettings, onOpenCommand, aiOpen, onToggleAi }: NavProps) {
  const [mouseY, setMouseY] = useState<number | null>(null)
  const [hoveredKey, setHoveredKey] = useState<string | null>(null)
  const itemRefs = useRef<Record<string, HTMLButtonElement | null>>({})

  const topEntries: DockEntry[] = APPS.map((item) => ({
    key: item.id,
    label: item.label,
    hint: item.shortcut,
    icon: item.icon,
    active: app === item.id,
    badge: item.id === 'today' ? waiting : 0,
    onClick: () => onOpen(item.id),
  }))

  const bottomEntries: DockEntry[] = [
    ...(onOpenCommand ? [{ key: 'cmdk', label: '⌘K', hint: '検索・移動', icon: Command, ariaLabel: 'コマンドパレット', onClick: onOpenCommand }] : []),
    ...(onToggleAi ? [{ key: 'ai-panel', label: 'AI欄', hint: 'Ctrl+.', icon: PanelRight, active: !!aiOpen, pressed: !!aiOpen, ariaLabel: 'AI パネル', onClick: onToggleAi }] : []),
    ...(onOpenSettings ? [{ key: 'settings', label: '設定', icon: Settings, onClick: onOpenSettings }] : []),
  ]

  function scaleFor(key: string): number {
    if (mouseY === null) return 1
    const el = itemRefs.current[key]
    if (!el) return 1
    const rect = el.getBoundingClientRect()
    const center = rect.top + rect.height / 2
    const dist = Math.abs(mouseY - center)
    // Smooth Gaussian curve: peak 1.28x under cursor, gentle ~1.11x on neighbors
    return 1 + 0.28 * Math.exp(-((dist / 54) ** 2))
  }

  function renderDockButton(entry: DockEntry) {
    const scale = scaleFor(entry.key)
    const Icon = entry.icon
    const hovered = hoveredKey === entry.key
    return (
      <div key={entry.key} className="relative flex items-center justify-center">
        {entry.active && (
          <span className="absolute left-0.5 h-5 w-1 rounded-full bg-accent transition-all duration-200" aria-hidden />
        )}
        <button
          ref={(el) => { itemRefs.current[entry.key] = el }}
          data-dock-item={entry.key}
          onClick={entry.onClick}
          onMouseEnter={() => setHoveredKey(entry.key)}
          onMouseLeave={() => setHoveredKey((cur) => (cur === entry.key ? null : cur))}
          aria-current={entry.active && !entry.ariaLabel ? 'page' : undefined}
          aria-pressed={entry.pressed}
          aria-label={entry.ariaLabel}
          title={entry.hint ? `${entry.label}（${entry.hint}）` : entry.label}
          style={{
            transform: `scale(${scale.toFixed(3)})`,
            transition: mouseY === null ? 'transform 220ms var(--ease-spring), background-color 150ms ease' : 'transform 90ms var(--ease-spring), background-color 150ms ease',
            zIndex: hovered ? 20 : 1,
          }}
          className={`flex w-14 flex-col items-center gap-0.5 rounded-xl py-2 text-[11px] will-change-transform ${
            entry.active ? 'bg-raised/90 font-semibold text-fg shadow-sm' : 'text-muted hover:bg-raised/60 hover:text-fg'
          }`}
        >
          <span className="relative">
            <Icon className="size-5" aria-hidden />
            {entry.badge ? <Badge count={entry.badge} /> : null}
          </span>
          {entry.label}
        </button>
        {hovered && (
          <span
            role="tooltip"
            className="pointer-events-none absolute left-full z-50 ml-2.5 flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-border bg-bg/90 px-2.5 py-1 text-xs font-medium text-fg shadow-lg backdrop-blur-md"
          >
            <span>{entry.ariaLabel ?? entry.label}</span>
            {entry.hint && <kbd className="rounded bg-raised px-1 py-0.5 text-[10px] text-muted">{entry.hint}</kbd>}
          </span>
        )}
      </div>
    )
  }

  return (
    <nav
      aria-label="アプリ"
      style={{ width: RAIL_WIDTH }}
      onMouseMove={(event) => setMouseY(event.clientY)}
      onMouseLeave={() => { setMouseY(null); setHoveredKey(null) }}
      className="relative z-40 hidden shrink-0 flex-col items-center gap-1.5 border-r border-border bg-surface/90 py-3 backdrop-blur-md md:flex"
    >
      {topEntries.map(renderDockButton)}
      <div className="flex-1" />
      {bottomEntries.map(renderDockButton)}
    </nav>
  )
}

export function BottomNav({ app, onOpen, waiting, onOpenSettings, onOpenCommand, onToggleAi, onCapture }: NavProps & { onCapture: () => void }) {
  const [more, setMore] = useState(false)
  useBackClose(more, () => setMore(false))
  const tab = (id: AppId) => {
    const item = APPS.find((entry) => entry.id === id)!
    const active = app === id
    return (
      <button key={id} onClick={() => onOpen(id)} aria-current={active ? 'page' : undefined}
        className={`relative flex flex-1 flex-col items-center gap-0.5 py-1.5 text-[11px] transition-colors ${active ? 'font-semibold text-fg' : 'text-muted'}`}>
        {active && <span className="absolute top-0 h-0.5 w-8 rounded-full bg-accent" aria-hidden />}
        <span className="relative"><item.icon className="size-5" aria-hidden />{id === 'today' && <Badge count={waiting} />}</span>
        {item.label}
      </button>
    )
  }
  const inMore = app === 'calendar'
  return (
    <nav aria-label="アプリ" className="relative shrink-0 border-t border-border bg-surface/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-md md:hidden">
      {more && <>
        <div className="fixed inset-0 z-30" onClick={() => setMore(false)} aria-hidden />
        <div role="menu" aria-label="その他のアプリ" className="ui-scale-in absolute bottom-full right-2 z-40 mb-2 w-48 rounded-xl border border-border bg-bg/95 py-1 text-sm shadow-xl backdrop-blur-md">
          {APPS.filter((item) => item.id === 'calendar').map((item) => (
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
            className="ui-pop-lg -mt-3 flex size-12 items-center justify-center rounded-full bg-accent text-accent-fg shadow-md">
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
