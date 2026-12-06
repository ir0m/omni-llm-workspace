import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { api, ApiError, type AiContextPack, type AppConfig, type Conversation, type Draft, type Executor, type Inbox, type ProjectList } from '../api'
import { APPS, AppRail, appFromHash, BottomNav, RAIL_WIDTH, type AppId } from './AppShell'
import Agenda from './Agenda'
import AiDrawer from './AiDrawer'
import ChatView from './ChatView'
import CommandPalette from './CommandPalette'
const DocsView = lazy(() => import('./DocsView'))
import { useBackClose } from '../backClose'
import SettingsDialog from './SettingsDialog'
import SharedLogPanel from './SharedLogPanel'
import Sidebar from './Sidebar'
import TodayView from './TodayView'
import { SIDEBAR, useWidth } from '../resize'
import { useSwipeNavigation } from '../swipe'

function idFromHash(): string | null {
  const match = window.location.hash.match(/^#\/c\/([\w-]+)$/)
  return match ? match[1] : null
}

const INBOX_EVERY = 5000

// Wide screens can hide the sidebar; remembered in this browser
const COLLAPSED = 'omni.sidebarCollapsed'
const wide = () => window.matchMedia('(min-width: 768px)').matches

function rememberedCollapsed(): boolean {
  try { return localStorage.getItem(COLLAPSED) === 'true' } catch { return false }
}

const BLANK: Draft = { temporary: false, mode: 'chat', project: null }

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

export default function Workspace({ onSignedOut }: { onSignedOut: () => void }) {
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [includeHidden, setIncludeHidden] = useState(false)
  const [selected, setSelected] = useState<string | null>(idFromHash)
  const [executors, setExecutors] = useState<Executor[]>([])
  const [projects, setProjects] = useState<ProjectList | null>(null)
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [collapsed, setCollapsed] = useState(rememberedCollapsed)
  const sidebar = useWidth('sidebar', SIDEBAR)
  // What the rail and the left sidebar take on a wide screen, so the panes beside the content leave it room
  const sideWidth = (wide() ? RAIL_WIDTH : 0) + (collapsed ? 0 : sidebar.width)
  const collapse = useCallback((value: boolean) => {
    setCollapsed(value)
    try { localStorage.setItem(COLLAPSED, String(value)) } catch { /* storage disabled */ }
  }, [])
  // The header's menu button: the drawer on phones, showing the hidden sidebar on wide screens
  const openMenu = useCallback(() => { if (wide()) collapse(false); else setDrawerOpen(true) }, [collapse])
  const [draft, setDraft] = useState<Draft>(BLANK)
  const [error, setError] = useState<string | null>(null)
  const [discovering, setDiscovering] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [aiOpen, setAiOpen] = useState(false)
  const [aiContext, setAiContext] = useState<AiContextPack | null>(null)
  const [docsProject, setDocsProject] = useState<{ name: string; tick: number } | null>(null)
  const [app, setApp] = useState<AppId>(() => appFromHash())
  const [transitionDir, setTransitionDir] = useState<'left' | 'right' | null>(null)
  const docs = app === 'docs'
  // Once opened, Docs stays mounted behind the other apps so unsaved edits survive switching back and forth
  const [docsOpened, setDocsOpened] = useState(docs)
  useEffect(() => { if (docs) setDocsOpened(true) }, [docs])
  const [inboxOffline, setInboxOffline] = useState(false)
  const [inbox, setInbox] = useState<Inbox | null>(null)
  // A new conversation started from the capture button gets the keyboard at once
  const [focusNew, setFocusNew] = useState(false)
  useBackClose(drawerOpen, () => setDrawerOpen(false))
  useBackClose(settingsOpen, () => setSettingsOpen(false))
  const discoveringRef = useRef(false)
  const lastDiscovery = useRef(0)

  const handle = useCallback(
    (error: unknown) => {
      if (error instanceof ApiError && error.status === 401) onSignedOut()
      else setError(error instanceof Error ? error.message : '処理に失敗しました')
    },
    [onSignedOut],
  )

  const quiet = useCallback(
    (error: unknown, shown = false) => {
      const closedAt = dismissedErrors()[error instanceof Error ? error.message : String(error)]
      if (shown || closedAt === undefined || Date.now() - closedAt >= DISMISS_FOR
        || (error instanceof ApiError && error.status === 401)) handle(error)
    },
    [handle],
  )

  const closeError = () => {
    if (error) rememberDismissed(error)
    setError(null)
  }

  const refresh = useCallback(() => {
    api.conversations(includeHidden).then(setConversations).catch((caught) => quiet(caught))
  }, [includeHidden, quiet])

  const discover = useCallback((force = false) => {
    if (!config?.capabilities?.includes('native_sessions')) return
    if (discoveringRef.current || (!force && Date.now() - lastDiscovery.current < 60_000)) return
    lastDiscovery.current = Date.now() // failed requests also wait before an automatic retry
    discoveringRef.current = true
    setDiscovering(true)
    api.discoverSessions().then((result) => {
      lastDiscovery.current = Date.now()
      if (result.errors.length) quiet(new Error(result.errors.join('／')), force)
      refresh()
    }).catch((caught) => quiet(caught, force)).finally(() => {
      discoveringRef.current = false
      setDiscovering(false)
    })
  }, [refresh, quiet, config])

  useEffect(() => {
    discover()
    const focus = () => discover()
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [discover])

  // Refresh on return to the tab as well as while the user is working here.
  useEffect(() => {
    let stopped = false
    let pending = false
    const load = async () => {
      if (pending || document.hidden) return
      pending = true
      try {
        const value = await api.inbox()
        if (!stopped) { setInbox(value); setInboxOffline(false) }
      } catch (caught) {
        if (stopped) return
        setInboxOffline(true)
        if (caught instanceof ApiError && caught.status === 401) onSignedOut()
      } finally {
        pending = false
      }
    }
    void load()
    const timer = window.setInterval(load, INBOX_EVERY)
    window.addEventListener('focus', load)
    return () => { stopped = true; window.clearInterval(timer); window.removeEventListener('focus', load) }
  }, [onSignedOut])

  const loadExecutors = useCallback(
    (force = false) => {
      api.executors(force).then(setExecutors).catch((caught) => quiet(caught, force))
    },
    [quiet],
  )

  const loadProjects = useCallback(() => {
    api.projects().then(setProjects).catch((caught) => quiet(caught))
  }, [quiet])

  const loadConfig = useCallback(() => {
    api.config().then(setConfig).catch((caught) => quiet(caught))
  }, [quiet])

  useEffect(refresh, [refresh])
  useEffect(loadConfig, [loadConfig])
  const settingsChanged = useCallback(() => {
    loadConfig()
    loadExecutors(true)
    loadProjects()
  }, [loadConfig, loadExecutors, loadProjects])
  useEffect(() => loadExecutors(), [loadExecutors])
  useEffect(() => {
    loadProjects()
    window.addEventListener('focus', loadProjects)  // git state changes outside the app
    return () => window.removeEventListener('focus', loadProjects)
  }, [loadProjects])
  useEffect(() => {
    const onHash = () => {
      const id = idFromHash()
      if (id) setDraft((current) => (current.temporary ? { ...current, temporary: false } : current))
      if (id || window.location.hash === '#/ai') setSelected(id)
      setApp(appFromHash())
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const select = useCallback((id: string | null) => {
    window.location.hash = id ? `#/c/${id}` : '#/ai'
    // A temporary draft applies to the one conversation made from it, never to the next new one
    if (id) setDraft((current) => (current.temporary ? { ...current, temporary: false } : current))
    setSelected(id)
    setApp('ai')
    setFocusNew(false)
    setDrawerOpen(false)
  }, [])

  const openApp = useCallback((next: AppId) => {
    setApp((prev) => {
      const prevIdx = APPS.findIndex((item) => item.id === prev)
      const nextIdx = APPS.findIndex((item) => item.id === next)
      if (prevIdx !== nextIdx) setTransitionDir(nextIdx > prevIdx ? 'left' : 'right')
      return next
    })
    // Back in the AI app, the conversation that was open is shown again
    window.location.hash = next === 'ai' && selected ? `#/c/${selected}` : APPS.find((item) => item.id === next)!.hash
    setDrawerOpen(false)
  }, [selected])

  const startNew = useCallback(
    (next: Draft) => {
      setDraft(next)
      select(null)
    },
    [select],
  )

  const capture = useCallback(() => {
    startNew(BLANK)
    setFocusNew(true)
  }, [startNew])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPaletteOpen((v) => !v)
      } else if ((event.metaKey || event.ctrlKey) && event.key === '.') {
        event.preventDefault()
        setAiOpen((v) => !v)
      } else if (event.altKey && !event.metaKey && !event.ctrlKey && ['1', '2', '3', '4'].includes(event.key)) {
        const targetApp = APPS[Number(event.key) - 1]
        if (targetApp) {
          event.preventDefault()
          openApp(targetApp.id)
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [openApp])

  const openAiWith = useCallback((pack: AiContextPack) => {
    setAiContext(pack)
    setAiOpen(true)
  }, [])

  const openDocsProject = useCallback((name: string) => {
    setDocsProject({ name, tick: Date.now() })
    openApp('docs')
  }, [openApp])

  const openCodeProject = useCallback((name: string) => {
    startNew({ temporary: false, mode: 'code', project: name })
  }, [startNew])

  const appIndex = APPS.findIndex((item) => item.id === app)
  const prevApp = appIndex > 0 ? APPS[appIndex - 1] : null
  const nextApp = appIndex >= 0 && appIndex < APPS.length - 1 ? APPS[appIndex + 1] : null
  const swipe = useSwipeNavigation({
    enabled: !settingsOpen && !paletteOpen,
    leftLabel: prevApp?.label ?? null,
    rightLabel: nextApp?.label ?? null,
    onSwipeLeft: () => { if (nextApp) openApp(nextApp.id) },
    onSwipeRight: () => { if (prevApp) openApp(prevApp.id) },
    onEdgeLeft: app === 'ai' && !drawerOpen ? () => setDrawerOpen(true) : undefined,
    onEdgeRight: !aiOpen ? () => setAiOpen(true) : undefined,
  })
  const viewAnim = transitionDir === 'left' ? 'ui-enter-left' : transitionDir === 'right' ? 'ui-enter-right' : ''

  const openSettings = config?.capabilities?.includes('settings') ? () => { setSettingsOpen(true); setDrawerOpen(false) } : null

  return (
    <div className="flex h-full flex-col overflow-hidden md:flex-row" {...swipe.handlers}>
      {swipe.hint && (
        <div
          aria-hidden
          style={{ opacity: Math.min(1, 0.35 + swipe.hint.progress * 0.65) }}
          className={`pointer-events-none fixed top-1/2 z-[75] flex -translate-y-1/2 items-center gap-1 rounded-full border border-border bg-bg/90 px-3 py-1.5 text-xs font-medium text-fg shadow-lg backdrop-blur-md ${
            swipe.hint.direction === 'right' ? 'left-3' : 'right-3'
          }`}
        >
          {swipe.hint.direction === 'right' && <ChevronLeft className="size-3.5 text-accent" />}
          <span>{swipe.hint.label}</span>
          {swipe.hint.direction === 'left' && <ChevronRight className="size-3.5 text-accent" />}
        </div>
      )}
      {error && <div role="alert" className="fixed inset-x-3 top-3 z-[70] mx-auto flex max-w-xl items-start gap-3 rounded-xl border border-danger bg-bg/95 p-3 text-sm shadow-lg backdrop-blur-md">
        <span className="flex-1 whitespace-pre-wrap">{error}</span>
        <button onClick={closeError} className="shrink-0 text-muted">閉じる</button>
      </div>}
      <AppRail app={app} onOpen={openApp} waiting={inbox?.approvals.length ?? 0} onOpenSettings={openSettings}
        onOpenCommand={() => setPaletteOpen(true)} aiOpen={aiOpen} onToggleAi={() => setAiOpen((v) => !v)} />
      <div className="flex min-h-0 min-w-0 flex-1">
        {app === 'ai' && <Sidebar
          nativeActions={config?.capabilities?.includes('native_session_actions') ?? false}
          conversations={conversations}
          projects={projects}
          selected={selected}
          includeHidden={includeHidden}
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          collapsed={collapsed}
          onCollapse={() => collapse(true)}
          width={sidebar.width}
          onWidth={sidebar.setWidth}
          onResetWidth={sidebar.reset}
          onToggleHidden={() => setIncludeHidden((value) => !value)}
          onSelect={select}
          onNew={startNew}
          onChanged={refresh}
          onRefresh={() => { setError(null); refresh(); discover(true) }}
          refreshing={discovering}
          serverUpdateNeeded={!!config && (!config.capabilities || !!config.restart_required)}
          onError={handle}
          onOpenDocs={null}
          docsActive={false}
          onOpenSettings={null}
          onSignOut={() => api.logout().finally(onSignedOut)}
        />}
        {settingsOpen && <SettingsDialog executors={executors} onClose={() => setSettingsOpen(false)} onChanged={settingsChanged}
          onDiscover={() => discover(true)} onDeletedAll={() => { select(null); refresh() }} />}
        {app === 'today' && <div key="today" className={`flex min-h-0 min-w-0 flex-1 ${viewAnim}`}>
          <TodayView inbox={inbox} conversations={conversations} onOpenConversation={select} onCapture={capture} onOpenApp={openApp} offline={inboxOffline}>
            <Agenda compact onSignedOut={onSignedOut} />
            <SharedLogPanel projects={projects} />
          </TodayView>
        </div>}
        {app === 'calendar' && <main key="calendar" className={`min-w-0 flex-1 overflow-y-auto ${viewAnim}`}><Agenda onSignedOut={onSignedOut} /></main>}
        {docsOpened && <div className={docs ? `flex min-w-0 flex-1 ${viewAnim}` : 'hidden'}>
          <Suspense fallback={<p className="p-4 text-sm text-muted">Docsを読み込み中…</p>}>
            <DocsView projects={projects} initialProject={docsProject} canEdit={!!config?.allow_file_edit} canCompile={!!config?.allow_compile}
              onOpenMenu={openMenu} showMenu={false} sidebarHidden={collapsed} sideWidth={wide() ? RAIL_WIDTH : 0}
              onProjectsChanged={loadProjects} onOpenCode={openCodeProject} onAskAi={openAiWith} onError={handle} />
          </Suspense>
        </div>}
        <div className={app === 'ai' ? `flex min-w-0 flex-1 ${viewAnim}` : 'hidden'}>
        <ChatView
          key={selected ?? `new-${draft.mode}-${draft.project}-${draft.temporary}`}
          conversationId={selected}
          draft={draft}
          onDraftChange={setDraft}
          executors={executors}
          projects={projects}
          config={config}
          onProjectsChanged={loadProjects}
          onRefreshExecutors={() => loadExecutors(true)}
          onOpenMenu={openMenu} sidebarHidden={collapsed} sideWidth={sideWidth}
          autoFocus={focusNew && !selected && app === 'ai'}
          onSelect={select}
          onChanged={refresh}
          onRunFinished={() => loadExecutors(false)}
          onOpenDocs={openDocsProject}
          onAskAi={openAiWith}
          onError={handle}
        />
        </div>
        <AiDrawer open={aiOpen} onClose={() => setAiOpen(false)} executors={executors} context={aiContext}
          onOpenConversation={select} onChanged={refresh} onError={handle} />
      </div>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} conversations={conversations} projects={projects}
        onOpenApp={openApp} onOpenConversation={select} onOpenProject={openDocsProject} onOpenSettings={openSettings}
        onToggleAi={() => setAiOpen((v) => !v)} onNewChat={capture} />
      <BottomNav app={app} onOpen={openApp} waiting={inbox?.approvals.length ?? 0} onOpenSettings={openSettings}
        onOpenCommand={() => setPaletteOpen(true)} onToggleAi={() => setAiOpen((v) => !v)} onCapture={capture} />
    </div>
  )
}
