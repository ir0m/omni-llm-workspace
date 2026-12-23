/**
 * The shell: spaces with their tabs on the left, one to four panes on the right.
 *
 * Every tab that is open or was used lately stays mounted as a sibling of the others, only its rectangle changes, so
 * splitting, moving and switching never reload a view or lose what was typed.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { api, ApiError, type AiContextPack, type AppConfig, type Conversation, type Executor, type Inbox, type InboxApproval, type ProjectList } from '../api'
import { useBackClose } from '../backClose'
import type { DocsTarget } from '../fileLinks'
import { SIDEBAR, useWidth } from '../resize'
import type { How, Shell } from '../shell'
import * as spaces from '../spaces'
import type { Place, Side, State, Tab } from '../spaces'
import { useSwipeNavigation } from '../swipe'
import { useSpaces } from '../useSpaces'
import { chatPlace } from './ChatList'
import { forgetDraft } from './ChatView'
import Finder from './Finder'
import Pane, { Divider, DropZones, type FileJump } from './Pane'
import PasskeyDialog from './PasskeyDialog'
import PhoneBar from './PhoneBar'
import SettingsDialog from './SettingsDialog'
import Sidebar from './Sidebar'
import { KIND, shortName } from './ui'

const INBOX_EVERY = 5000
const KEEP_HIDDEN = 8
const COLLAPSED = 'omni.sidebarCollapsed'
const WIDE = '(min-width: 768px)'

function rememberedCollapsed(): boolean {
  try { return localStorage.getItem(COLLAPSED) === 'true' } catch { return false }
}

// Errors from loads the screen starts by itself (reload, focus) stay closed for a day once closed,
// so the same failure doesn't reappear on every reload. Errors from the user's own actions always show.
const DISMISSED = 'omni.dismissedErrors'
const DISMISS_FOR = 24 * 60 * 60 * 1000

function dismissedErrors(): Record<string, number> {
  try {
    const saved = JSON.parse(localStorage.getItem(DISMISSED) ?? '{}')
    return saved && typeof saved === 'object' ? saved : {}
  } catch {
    return {}
  }
}

function rememberDismissed(message: string) {
  const now = Date.now()
  const kept = Object.fromEntries(Object.entries(dismissedErrors()).filter(([, at]) => now - at < DISMISS_FOR))
  try { localStorage.setItem(DISMISSED, JSON.stringify({ ...kept, [message]: now })) } catch { /* storage disabled or full */ }
}

function useWide(): boolean {
  const [wide, setWide] = useState(() => window.matchMedia(WIDE).matches)
  useEffect(() => {
    const query = window.matchMedia(WIDE)
    const update = () => setWide(query.matches)
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])
  return wide
}

type HistoryState = { tab?: string; omniOverlay?: number } | null

export default function Workspace({ onSignedOut }: { onSignedOut: () => void }) {
  const wide = useWide()
  const wideNow = useRef(wide)
  wideNow.current = wide
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [executors, setExecutors] = useState<Executor[]>([])
  const [projects, setProjects] = useState<ProjectList | null>(null)
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [approvals, setApprovals] = useState<Inbox['approvals']>([])
  const [error, setError] = useState<string | null>(null)
  const [discovering, setDiscovering] = useState(false)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [collapsed, setCollapsed] = useState(rememberedCollapsed)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [passkeysOpen, setPasskeysOpen] = useState(false)
  const [finderOpen, setFinderOpen] = useState(false)
  const [dragged, setDragged] = useState<string | null>(null)
  const [unsaved, setUnsaved] = useState<Set<string>>(new Set())
  const [contexts, setContexts] = useState<Record<string, AiContextPack>>({})
  const [jump, setJump] = useState<FileJump | null>(null)
  const sidebar = useWidth('sidebar', SIDEBAR)
  useBackClose(drawerOpen && !wide, () => setDrawerOpen(false))
  useBackClose(settingsOpen, () => setSettingsOpen(false))
  useBackClose(passkeysOpen, () => setPasskeysOpen(false))
  useBackClose(finderOpen, () => setFinderOpen(false))

  // --- Errors and data ---------------------------------------------------------------------------------------------

  const handle = useCallback((caught: unknown) => {
    if (caught instanceof ApiError && caught.status === 401) onSignedOut()
    else setError(caught instanceof Error ? caught.message : '処理に失敗しました')
  }, [onSignedOut])

  const quiet = useCallback((caught: unknown, shown = false) => {
    const closedAt = dismissedErrors()[caught instanceof Error ? caught.message : String(caught)]
    if (shown || closedAt === undefined || Date.now() - closedAt >= DISMISS_FOR
      || (caught instanceof ApiError && caught.status === 401)) handle(caught)
  }, [handle])

  const refreshConversations = useCallback(() => {
    api.conversations(true).then(setConversations).catch((caught) => quiet(caught))
  }, [quiet])
  const refreshExecutors = useCallback((force = false) => {
    api.executors(force).then(setExecutors).catch((caught) => quiet(caught, force))
  }, [quiet])
  const refreshProjects = useCallback(() => api.projects().then(setProjects).catch((caught) => quiet(caught)), [quiet])
  const loadConfig = useCallback(() => { api.config().then(setConfig).catch((caught) => quiet(caught)) }, [quiet])
  const runningNow = useRef<string | null>(null)
  const listed = useRef(conversations)
  listed.current = conversations
  const loadInbox = useCallback(async () => {
    try {
      const { approvals, working } = await api.inbox()
      // A chat in a hidden tab has no stream: this is how its reply finishing gets noticed
      // (one that waits for an approval is listed there, not under working)
      const ids = new Set([...working, ...approvals].map((item) => item.run_id))
      const running = [...ids].sort().join()
      // The list can also be older than the end of a run (both were on their way at the same time)
      const stale = listed.current.some((item) => item.active_run && !ids.has(item.active_run))
      if (stale || (runningNow.current !== null && runningNow.current !== running)) refreshConversations()
      runningNow.current = running
      // Keep the whole workspace from rendering again for identical polls.
      setApprovals((previous) => JSON.stringify(previous) === JSON.stringify(approvals) ? previous : approvals)
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 401) onSignedOut()
    }
  }, [onSignedOut, refreshConversations])

  const discoveringRef = useRef(false)
  const lastDiscovery = useRef(0)
  const canDiscover = !!config?.capabilities?.includes('native_sessions')
  const discover = useCallback((force = false) => {
    if (!canDiscover || discoveringRef.current || (!force && Date.now() - lastDiscovery.current < 60_000)) return
    lastDiscovery.current = Date.now() // failed requests also wait before an automatic retry
    discoveringRef.current = true
    setDiscovering(true)
    api.discoverSessions().then((result) => {
      lastDiscovery.current = Date.now()
      if (result.errors.length) quiet(new Error(result.errors.join('／')), force)
      refreshConversations()
    }).catch((caught) => quiet(caught, force)).finally(() => {
      discoveringRef.current = false
      setDiscovering(false)
    })
  }, [refreshConversations, quiet, canDiscover])

  useEffect(refreshConversations, [refreshConversations])
  useEffect(loadConfig, [loadConfig])
  useEffect(() => refreshExecutors(), [refreshExecutors])
  useEffect(() => {
    void refreshProjects()
    const focus = () => { void refreshProjects() }  // git state changes outside the app
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [refreshProjects])
  useEffect(() => {
    discover()
    const focus = () => discover()
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [discover])
  useEffect(() => {
    let pending = false
    const load = async () => {
      if (pending || document.hidden) return
      pending = true
      try { await loadInbox() } finally { pending = false }
    }
    void load()
    const timer = window.setInterval(load, INBOX_EVERY)
    window.addEventListener('focus', load)
    return () => { window.clearInterval(timer); window.removeEventListener('focus', load) }
  }, [loadInbox])

  // --- Spaces, tabs and the address bar ----------------------------------------------------------------------------

  // Read by actions before React renders, so an edit made a moment ago still counts
  const dirty = useRef(new Set<string>())
  const markDirty = useCallback((id: string, value: boolean) => {
    if (dirty.current.has(id) === value) return
    if (value) dirty.current.add(id); else dirty.current.delete(id)
    setUnsaved(new Set(dirty.current))
  }, [])
  const { state, latest, change } = useSpaces({ protectedTabs: () => dirty.current, onError: handle })

  /** Every change goes through here: it asks before unsaved edits are lost and keeps the browser's history in step. */
  const apply = useCallback((next: State, history: 'push' | 'replace' | 'none' = 'push'): boolean => {
    const before = latest.current
    if (next === before) return true
    const tabs = new Map(next.spaces.flatMap((space) => space.tabs.map((tab) => [tab.id, tab] as const)))
    const old = before.spaces.flatMap((space) => space.tabs)
    const lost = old.filter((tab) => {
      const now = tabs.get(tab.id)
      return dirty.current.has(tab.id) && (!now || !spaces.samePlace(now, tab))
    })
    if (lost.length) {
      const names = lost.map((tab) => tab.ref?.split('/').pop() ?? 'ファイル').join('、')
      if (!window.confirm(`${names} に保存していない変更があります。破棄して移動しますか？`)) return false
      for (const tab of lost) markDirty(tab.id, false)
    }
    for (const tab of old) if (!tabs.has(tab.id)) forgetDraft(tab.id)
    const wasShown = spaces.leaves(spaces.layoutOf(before).root)
    const wasFocused = spaces.focused(before)
    change(next)
    const tab = spaces.focused(next)
    const hash = spaces.toHash(tab)
    if (history !== 'none' && (window.location.hash !== hash || (window.history.state as HistoryState)?.tab !== tab.id)) {
      // Clicking between panes that are both on the screen is not a step worth going back to
      const step = history === 'push' && (tab.id === wasFocused.id ? !spaces.samePlace(tab, wasFocused) : before.current !== next.current || !wasShown.includes(tab.id))
      // An open overlay has its own entry on top: the new place takes it over
      const overlay = (window.history.state as HistoryState)?.omniOverlay !== undefined
      if (step && !overlay) window.history.pushState({ tab: tab.id }, '', hash)
      else window.history.replaceState({ tab: tab.id }, '', hash)
    }
    return true
  }, [change, latest, markDirty])

  const followAddress = useCallback(() => {
    const current = latest.current
    const place = spaces.fromHash(window.location.hash)
    const id = (window.history.state as HistoryState)?.tab
    const correct = () => {
      const tab = spaces.focused(latest.current)
      window.history.replaceState({ ...(window.history.state ?? {}), tab: tab.id }, '', spaces.toHash(tab))
    }
    const known = id ? spaces.findTab(current, id) : null
    let next = current
    if (known && place) {
      // A chat's address doesn't name its project: keep what the tab knows
      const project = place.kind === 'chat' && place.ref ? (known.tab.ref === place.ref ? known.tab.project : null) : place.project
      const target = { ...place, project }
      next = spaces.show(spaces.samePlace(known.tab, target) ? current : spaces.go(current, known.tab.id, target), known.tab.id)
    } else if (place && !spaces.samePlace(place, spaces.START) && spaces.toHash(place) !== spaces.toHash(spaces.focused(current))) {
      next = spaces.open(current, place, spaces.focused(current).kind === 'start' ? 'here' : 'tab')
    }
    if (next !== current && !apply(next, 'none')) { correct(); return }
    correct()
  }, [apply, latest])

  useEffect(() => {
    followAddress()  // the address this page was opened with
    window.addEventListener('popstate', followAddress)
    return () => window.removeEventListener('popstate', followAddress)
  }, [followAddress])

  const open = useCallback((place: Place, how: How, from?: string) => {
    // A reply to a tab that is no longer on the screen must not change another one
    const next = spaces.open(latest.current, place, how, from, wideNow.current)
    setDrawerOpen(false)
    return apply(next)
  }, [apply, latest])

  const openFile = useCallback((target: DocsTarget, from?: string) => {
    if (!open({ kind: 'file', project: target.project, ref: target.path ?? null }, from ? 'beside' : 'tab', from)) return
    if (target.path && (target.line || target.heading || target.page)) setJump({ ...target, path: target.path, tick: Date.now() })
  }, [open])

  const askAi = useCallback((pack: AiContextPack, from: string) => {
    const place: Place = { kind: 'chat', project: pack.project, ref: null }
    // A chat still waiting for its question about something else is used again
    const waiting = spaces.spaceOf(latest.current).tabs.find((tab) => tab.kind === 'chat' && tab.ref === null && contexts[tab.id])
    if (waiting) apply(spaces.show(spaces.go(latest.current, waiting.id, place), waiting.id, spaces.leaves(spaces.layoutOf(latest.current).root).find((id) => id !== from)))
    else open(place, 'beside', from)
    const id = spaces.focused(latest.current).id
    setContexts((current) => ({ ...current, [id]: pack }))
  }, [apply, latest, open, contexts])

  const forgetConversation = useCallback((id: string) => {
    let next = latest.current
    for (const tab of next.spaces.flatMap((space) => space.tabs)) {
      if (tab.kind === 'chat' && tab.ref === id) next = spaces.go(next, tab.id, { kind: 'start', project: tab.project, ref: null })
    }
    apply(next, 'replace')
  }, [apply, latest])

  const close = useCallback((id: string) => apply(spaces.close(latest.current, id), 'replace'), [apply, latest])
  const newTab = useCallback(() => { setDrawerOpen(false); apply(spaces.open(latest.current, spaces.START, 'tab')) }, [apply, latest])
  const showTab = useCallback((id: string) => { setDrawerOpen(false); setFinderOpen(false); apply(spaces.show(latest.current, id)) }, [apply, latest])
  const split = useCallback((id: string, side: 'right' | 'bottom') => {
    const current = latest.current
    const shown = spaces.leaves(spaces.layoutOf(current).root)
    // A tab already on the screen gets a new page beside it; another one goes beside what is shown
    apply(shown.includes(id) ? spaces.splitWith(current, id, side) : spaces.dock(current, id, spaces.layoutOf(current).focus, side))
  }, [apply, latest])

  // --- What is on the screen ---------------------------------------------------------------------------------------

  const layout = spaces.layoutOf(state)
  const measured = useMemo(() => spaces.measure(wide ? layout.root : layout.focus), [wide, layout])
  const shown = measured.panes.map((pane) => pane.tab)
  const tabs = useMemo(() => state.spaces.flatMap((space) => space.tabs), [state.spaces])
  const focusedTab = tabs.find((tab) => tab.id === layout.focus)!

  // Recently used tabs, newest first: they stay mounted, and so do tabs with unsaved edits
  const recent = useRef<string[]>([])
  recent.current = [...shown, ...recent.current.filter((id) => !shown.includes(id))]
  const alive = new Set([...recent.current.slice(0, shown.length + KEEP_HIDDEN), ...unsaved])
  // Hidden panes keep their last size, so coming back needs no new layout
  const rects = useRef(new Map<string, spaces.Rect>())
  for (const pane of measured.panes) rects.current.set(pane.tab, pane.rect)

  const area = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ width: window.innerWidth, height: window.innerHeight })
  useLayoutEffect(() => {
    const element = area.current!
    const update = () => setSize({ width: element.clientWidth, height: element.clientHeight })
    update()
    const observer = new ResizeObserver(update)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  const titles = useCallback((tab: Tab): string => {
    if (tab.name) return tab.name
    if (tab.kind === 'chat') return tab.ref ? conversations.find((item) => item.id === tab.ref)?.title || 'チャット' : '新しいチャット'
    if (tab.kind === 'start') return tab.project ? shortName(tab.project) : KIND.start.label
    if (tab.kind === 'file' && tab.ref) return tab.ref.split('/').pop()!
    return KIND[tab.kind].label
  }, [conversations])

  const busy = useCallback((tab: Tab) => {
    if (tab.kind === 'graph') return approvals.some((item) => item.workflow_id && item.project === tab.project) ? 'waiting' as const : null
    if (tab.kind !== 'chat' || !tab.ref) return null
    if (approvals.some((item) => !item.workflow_id && item.conversation_id === tab.ref)) return 'waiting' as const
    return conversations.find((item) => item.id === tab.ref)?.active_run ? 'running' as const : null
  }, [approvals, conversations])

  const focusedTitle = titles(focusedTab)
  useEffect(() => {
    if (focusedTab.kind !== 'chat') document.title = `${focusedTitle} · OmniLLMWorkspace`
  }, [focusedTab.kind, focusedTitle])

  const openSettings = useMemo(() => config?.capabilities?.includes('settings') ? () => { setDrawerOpen(false); setSettingsOpen(true) } : null, [config])
  const shell = useMemo<Shell>(() => ({
    conversations, projects, executors, config, approvals, open, openFile, askAi, forgetConversation, refreshConversations, refreshProjects,
    refreshExecutors, refreshInbox: () => { void loadInbox() }, discover: canDiscover ? () => discover(true) : null, discovering, openSettings, onError: handle,
  }), [conversations, projects, executors, config, approvals, open, openFile, askAi, forgetConversation, refreshConversations, refreshProjects,
    refreshExecutors, loadInbox, canDiscover, discover, discovering, openSettings, handle])

  const openApproval = useCallback((item: InboxApproval) => {
    open(item.workflow_id ? { kind: 'graph', project: item.project, ref: item.workflow_id } : chatPlace({ id: item.conversation_id, project: item.project }), 'tab')
  }, [open])

  const collapse = useCallback((value: boolean) => {
    setCollapsed(value)
    try { localStorage.setItem(COLLAPSED, String(value)) } catch { /* storage disabled */ }
  }, [])

  // --- Keyboard and touch ------------------------------------------------------------------------------------------

  const spaceTabs = spaces.spaceOf(state).tabs
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.isComposing) return
      if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setFinderOpen((value) => !value)
        return
      }
      if (!event.altKey || event.metaKey || event.ctrlKey || document.querySelector('[aria-modal="true"]')) return
      const digit = event.code.match(/^Digit([1-9])$/)
      const focus = spaces.layoutOf(latest.current).focus
      if (event.code === 'KeyN') newTab()
      else if (event.code === 'KeyW') close(focus)
      else if (event.code === 'KeyS' && wideNow.current) split(focus, event.shiftKey ? 'bottom' : 'right')
      else if (digit) {
        const tab = spaces.spaceOf(latest.current).tabs[Number(digit[1]) - 1]
        if (!tab) return
        showTab(tab.id)
      } else return
      event.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [close, latest, newTab, showTab, split])

  const index = spaceTabs.findIndex((tab) => tab.id === layout.focus)
  const [previous, following] = [spaceTabs[index - 1], spaceTabs[index + 1]]
  const swipe = useSwipeNavigation({
    enabled: !wide && !settingsOpen && !finderOpen && !passkeysOpen && !drawerOpen,
    leftLabel: previous ? titles(previous) : null,
    rightLabel: following ? titles(following) : null,
    onSwipeLeft: () => { if (following) showTab(following.id) },
    onSwipeRight: () => { if (previous) showTab(previous.id) },
    onEdgeLeft: () => setDrawerOpen(true),
  })

  const notice = config && (!config.capabilities || config.restart_required) ? '新機能の反映待ちです。サーバーを再起動すると利用できます。' : null
  const closeError = () => {
    if (error) rememberDismissed(error)
    setError(null)
  }
  const focusPane = (id: string) => { if (id !== layout.focus) apply(spaces.show(latest.current, id)) }

  return <div className="flex h-full flex-col overflow-hidden" {...swipe.handlers}>
    {swipe.hint && <div aria-hidden style={{ opacity: Math.min(1, 0.35 + swipe.hint.progress * 0.65) }}
      className={`pointer-events-none fixed top-1/2 z-[75] flex max-w-[60vw] -translate-y-1/2 items-center gap-1 rounded-full border border-border bg-bg px-3 py-1.5 text-xs font-medium shadow-lg ${swipe.hint.direction === 'right' ? 'left-3' : 'right-3'}`}>
      {swipe.hint.direction === 'right' && <ChevronLeft className="size-3.5 shrink-0 text-accent" />}
      <span className="truncate">{swipe.hint.label}</span>
      {swipe.hint.direction === 'left' && <ChevronRight className="size-3.5 shrink-0 text-accent" />}
    </div>}
    {error && <div role="alert" className="fixed inset-x-3 top-3 z-[95] mx-auto flex max-w-xl items-start gap-3 rounded-xl border border-danger bg-bg p-3 text-sm shadow-lg">
      <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{error}</span>
      <button onClick={closeError} className="shrink-0 text-muted">閉じる</button>
    </div>}

    <div className="flex min-h-0 flex-1">
      <Sidebar state={state} shown={shown} focus={layout.focus} titles={titles} busy={busy} unsaved={unsaved} approvals={approvals} wide={wide} notice={notice}
        open={drawerOpen} onClose={() => setDrawerOpen(false)} collapsed={collapsed} onCollapse={() => collapse(true)}
        width={sidebar.width} onWidth={sidebar.setWidth} onResetWidth={sidebar.reset} dragged={dragged}
        actions={{
          show: showTab, close, split, drag: setDragged, rename: (id, name) => { apply(spaces.nameTab(latest.current, id, name), 'none') },
          closeOthers: (id) => apply(spaceTabs.filter((tab) => tab.id !== id).reduce((next, tab) => spaces.close(next, tab.id), spaces.show(latest.current, id)), 'replace'),
          move: (id, space, before) => { setDragged(null); apply(spaces.moveTab(latest.current, id, space, before), 'replace') },
        }}
        onSearch={() => { setDrawerOpen(false); setFinderOpen(true) }} onNewTab={newTab}
        onApproval={openApproval} onSpace={(id) => apply(spaces.switchTo(latest.current, id))}
        onAddSpace={() => {
          const used = latest.current.spaces.map((space) => space.color)
          apply(spaces.addSpace(latest.current, '新しいスペース', spaces.COLORS.find((color) => !used.includes(color)) ?? spaces.COLORS[0]))
          return latest.current.current
        }}
        onEditSpace={(id, patch) => apply(spaces.editSpace(latest.current, id, patch))} onRemoveSpace={(id) => apply(spaces.removeSpace(latest.current, id), 'replace')}
        onSettings={openSettings} onPasskeys={() => { setDrawerOpen(false); setPasskeysOpen(true) }} onSignOut={() => { void api.logout().finally(onSignedOut) }} />

      <div ref={area} className="relative min-w-0 flex-1 overflow-hidden">
        {tabs.filter((tab) => alive.has(tab.id)).map((tab) => {
          const visible = shown.includes(tab.id)
          const rect = !wide ? { x: 0, y: 0, w: 1, h: 1 } : rects.current.get(tab.id) ?? { x: 0, y: 0, w: 1, h: 1 }
          return <Pane key={tab.id} tab={tab} title={titles(tab)} shell={shell} rect={rect} width={rect.w * size.width} visible={visible} focused={tab.id === layout.focus}
            wide={wide} panes={shown.length} jump={jump && tab.kind === 'file' && jump.project === tab.project && jump.path === tab.ref ? jump : null}
            context={contexts[tab.id] ?? null}
            onContextUsed={() => setContexts(({ [tab.id]: _used, ...rest }) => rest)}
            onFocus={() => focusPane(tab.id)}
            onOpenMenu={!wide ? () => setDrawerOpen(true) : collapsed && rect.x === 0 && rect.y === 0 ? () => collapse(false) : null}
            onPlace={(place, replace) => apply(spaces.go(latest.current, tab.id, place), replace ? 'replace' : 'push')}
            onKind={(kind) => {
              const existing = [...spaces.spaceOf(latest.current).tabs].reverse().find((item) => item.kind === kind && item.project === tab.project)
              if (existing) apply(spaces.show(latest.current, existing.id, tab.id))
              else open({ kind, project: tab.project, ref: null }, 'tab', tab.id)
            }}
            onSplit={(side) => split(tab.id, side)}
            onUnsplit={() => apply(spaces.unsplit(latest.current, tab.id), 'replace')}
            onDirty={markDirty}
            onMoved={(from, to) => {
              // Every tab showing the renamed file or a file of the renamed folder follows it
              let next = latest.current
              for (const other of next.spaces.flatMap((space) => space.tabs)) {
                if (other.kind !== 'file' || other.project !== tab.project || !other.ref || dirty.current.has(other.id)) continue
                if (other.ref === from || other.ref.startsWith(`${from}/`)) next = spaces.go(next, other.id, { ...other, ref: to === null ? null : to + other.ref.slice(from.length) })
              }
              apply(next, 'replace')
            }} />
        })}
        {wide && measured.dividers.map((divider) => <Divider key={divider.path || 'root'} {...divider} size={size}
          onRatio={(ratio) => {
            const current = latest.current
            const now = spaces.layoutOf(current)
            apply({ ...current, layouts: { ...current.layouts, [current.current]: { ...now, root: spaces.setRatio(now.root, divider.path, ratio) } } }, 'none')
          }} />)}
        {wide && dragged && spaceTabs.some((tab) => tab.id === dragged) && <DropZones panes={measured.panes} full={shown.length >= spaces.MAX_PANES && !shown.includes(dragged)}
          onDrop={(pane, side: Side) => { const id = dragged; setDragged(null); apply(spaces.dock(latest.current, id, pane, side)) }} />}
      </div>
    </div>
    {!wide && <PhoneBar waiting={approvals.length} count={spaceTabs.length} onTabs={() => setDrawerOpen(true)} onNewTab={newTab} onSearch={() => setFinderOpen(true)} onSettings={openSettings} />}

    {finderOpen && <Finder shell={shell} project={focusedTab.project} autoFocus
      onOpen={(place, how) => { open(place, how === 'here' && focusedTab.kind !== 'start' ? 'tab' : how); setFinderOpen(false) }}
      overlay={{ onClose: () => setFinderOpen(false), onShow: showTab,
        tabs: state.spaces.flatMap((space) => space.tabs.filter((tab) => tab.kind !== 'start' || tab.project).map((tab) => ({ tab, title: titles(tab), space: state.spaces.length > 1 ? space.name : '' }))) }} />}
    {settingsOpen && <SettingsDialog executors={executors} onClose={() => setSettingsOpen(false)}
      onChanged={() => { loadConfig(); refreshExecutors(true); void refreshProjects() }} onDiscover={() => discover(true)}
      onDeletedAll={() => {
        let next = latest.current
        for (const tab of tabs) if (tab.kind === 'chat' && tab.ref) next = spaces.go(next, tab.id, { kind: 'start', project: tab.project, ref: null })
        apply(next, 'replace')
        refreshConversations()
      }} />}
    {passkeysOpen && <PasskeyDialog onClose={() => setPasskeysOpen(false)} onSignedOut={onSignedOut} />}
  </div>
}
