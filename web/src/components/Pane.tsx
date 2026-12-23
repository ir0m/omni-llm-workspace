/** One tab on the screen: a header with where it is, and the view of its kind. */
import { lazy, Suspense, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Columns2, CopyPlus, Maximize2, Minimize2, MoreHorizontal, PanelLeft, Rows2, X } from 'lucide-react'
import type { AiContextPack } from '../api'
import type { DocsTarget } from '../fileLinks'
import type { Shell } from '../shell'
import type { Place, Rect, Side, Space, Tab, TabKind } from '../spaces'
import ChatView from './ChatView'
import Finder from './Finder'
import { DOT, TAB_DRAG } from './Sidebar'
import { below, KIND, Menu, MenuItem, MenuLine, projectKinds, shortName, type Point } from './ui'

const DocsView = lazy(() => import('./DocsView'))
const GitPanel = lazy(() => import('./GitPanel'))
const GraphView = lazy(() => import('./GraphView'))
const ScriptsPanel = lazy(() => import('./ScriptsPanel'))
const TerminalPanel = lazy(() => import('./TerminalPanel'))

export type FileJump = DocsTarget & { path: string; tick: number }

export type PaneProps = {
  tab: Tab; title: string; shell: Shell; rect: Rect
  /** Pixels, for views that change with their own width rather than the window's */
  width: number
  visible: boolean; focused: boolean; wide: boolean; panes: number
  jump: FileJump | null
  context: AiContextPack | null
  onContextUsed: () => void
  onFocus: () => void
  onOpenMenu: (() => void) | null
  /** false when the user kept unsaved edits */
  onPlace: (place: Place, replace?: boolean) => boolean
  onKind: (kind: TabKind) => void
  canBack: boolean; canForward: boolean
  onStep: (by: -1 | 1) => void
  zoomed: boolean
  onZoom: () => void
  onDuplicate: () => void
  onClose: () => void
  /** The other spaces, to move the tab to */
  spaces: Space[]
  onSpace: (id: string) => void
  onSplit: (side: 'right' | 'bottom') => void
  onUnsplit: () => void
  onDirty: (id: string, dirty: boolean) => void
  /** A file or folder was renamed, or deleted (null) */
  onMoved: (from: string, to: string | null) => void
}

// Below this width of the pane the project's other views are in the menu
const NAV = 640

const percent = (value: number) => `${value * 100}%`

export default function Pane(props: PaneProps) {
  const { tab, title, shell, rect, width, visible, focused, wide, panes } = props
  const { icon: Icon } = KIND[tab.kind]
  const [actions, setActions] = useState<HTMLElement | null>(null)
  const [menu, setMenu] = useState<Point | null>(null)
  const run = (action: () => void) => () => { setMenu(null); action() }
  const kinds = projectKinds(shell.config?.capabilities)
  const missing = tab.project !== null && tab.kind !== 'chat' && !!shell.projects && !shell.projects.projects.some((item) => item.name === tab.project)
  const button = 'shrink-0 rounded-lg p-1.5 text-muted hover:bg-raised hover:text-fg'

  return <section aria-label={title} data-pane={tab.id} inert={!visible} onPointerDownCapture={props.onFocus} onFocusCapture={visible ? props.onFocus : undefined}
    style={{ left: percent(rect.x), top: percent(rect.y), width: percent(rect.w), height: percent(rect.h), visibility: visible ? 'visible' : 'hidden' }}
    className={`absolute flex min-h-0 min-w-0 flex-col bg-bg ${rect.x > 0 ? 'border-l border-border' : ''} ${rect.y > 0 ? 'border-t border-border' : ''}`}>
    <header className={`flex h-11 shrink-0 items-center gap-1.5 border-b px-2 ${focused && panes > 1 ? 'border-accent/60 bg-surface' : 'border-border'}`}>
      {props.onOpenMenu && <button onClick={props.onOpenMenu} aria-label="サイドバーを開く" className={button}><PanelLeft className="size-4.5" aria-hidden /></button>}
      {(wide || props.canBack || props.canForward) && <span className="flex shrink-0 items-center">
        <button onClick={() => props.onStep(-1)} disabled={!props.canBack} aria-label="このタブで戻る" title="戻る" className={`${button} disabled:opacity-30`}><ArrowLeft className="size-4" aria-hidden /></button>
        {(wide || props.canForward) && <button onClick={() => props.onStep(1)} disabled={!props.canForward} aria-label="このタブで進む" title="進む" className={`${button} disabled:opacity-30`}><ArrowRight className="size-4" aria-hidden /></button>}
      </span>}
      <Icon className={`ml-1 size-4 shrink-0 ${focused ? 'text-accent' : 'text-muted'}`} aria-hidden />
      {tab.project && tab.kind !== 'start' && <>
        <button onClick={() => props.onPlace({ kind: 'start', project: tab.project, ref: null })} title={`${tab.project} のトップへ`} aria-label={`プロジェクト ${tab.project}`}
          className="min-w-0 max-w-[40%] shrink-0 truncate rounded px-1 py-0.5 text-sm text-muted hover:bg-raised hover:text-fg">{shortName(tab.project)}</button>
        <span className="text-muted" aria-hidden>/</span>
      </>}
      <h1 className="min-w-0 flex-1 truncate text-sm font-medium" title={title}>{tab.kind === 'start' ? (tab.project ? 'プロジェクト' : '検索') : title}</h1>
      <div ref={setActions} className="flex shrink-0 items-center gap-0.5" />
      {tab.project && tab.kind !== 'start' && width >= NAV && <nav aria-label={`${shortName(tab.project)} の表示`} className="flex shrink-0 items-center gap-0.5">
        {kinds.map((kind) => {
          const { icon: KindIcon, label } = KIND[kind]
          return <button key={kind} onClick={() => { if (kind !== tab.kind) props.onKind(kind) }} aria-current={kind === tab.kind ? 'page' : undefined} aria-label={label} title={label}
            className={`flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs ${kind === tab.kind ? 'bg-raised font-medium text-fg' : 'text-muted hover:bg-raised/60 hover:text-fg'}`}>
            <KindIcon className="size-4" aria-hidden />{width >= 1000 && <span>{label}</span>}</button>
        })}
      </nav>}
      <span className="ml-0.5 flex shrink-0 items-center">
        {wide && width >= 440 && panes < 4 && <button onClick={() => props.onSplit('right')} aria-label="右に分割" title="右に分割（Alt+S）" className={button}><Columns2 className="size-4" aria-hidden /></button>}
        {wide && width >= 440 && panes < 4 && <button onClick={() => props.onSplit('bottom')} aria-label="下に分割" title="下に分割（Alt+Shift+S）" className={button}><Rows2 className="size-4" aria-hidden /></button>}
        <button onClick={props.onZoom} aria-pressed={props.zoomed} aria-label={props.zoomed ? '全画面をやめる' : '全画面'} title={props.zoomed ? '全画面をやめる（Alt+Enter）' : '全画面（Alt+Enter）'} className={button}>
          {props.zoomed ? <Minimize2 className="size-4" aria-hidden /> : <Maximize2 className="size-4" aria-hidden />}</button>
        <button onClick={(event) => setMenu(below(event.currentTarget))} aria-label="画面の操作" aria-haspopup="menu" className={button}><MoreHorizontal className="size-4" aria-hidden /></button>
        {panes > 1 && <button onClick={props.onUnsplit} aria-label="分割を閉じる" title="分割を閉じる" className={button}><X className="size-4" aria-hidden /></button>}
      </span>
      {menu && <Menu at={menu} label="画面の操作" onClose={() => setMenu(null)}>
        {tab.project && width < NAV && <>
          {kinds.filter((kind) => kind !== tab.kind).map((kind) => <MenuItem key={kind} icon={KIND[kind].icon} label={KIND[kind].label} onClick={run(() => props.onKind(kind))} />)}
          <MenuLine /></>}
        <MenuItem icon={CopyPlus} label="新しいタブに複製" onClick={run(props.onDuplicate)} />
        {wide && panes < 4 && <MenuItem icon={Columns2} label="右に分割" hint="Alt S" onClick={run(() => props.onSplit('right'))} />}
        {wide && panes < 4 && <MenuItem icon={Rows2} label="下に分割" hint="Alt Shift S" onClick={run(() => props.onSplit('bottom'))} />}
        {props.spaces.length > 0 && <MenuLine />}
        {props.spaces.map((space) => <MenuItem key={space.id} label={`「${space.name}」へ移す`} onClick={run(() => props.onSpace(space.id))}
          icon={() => <span className={`mx-0.5 size-3 shrink-0 rounded-full ${DOT[space.color] ?? DOT.indigo}`} />} />)}
        <MenuLine />
        <MenuItem icon={X} label="タブを閉じる" hint="Alt W" onClick={run(props.onClose)} />
      </Menu>}
    </header>
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      {missing ? <div className="m-auto max-w-sm p-6 text-center text-sm">
        <p>プロジェクト「{tab.project}」が見つかりません。</p>
        <p className="mt-1 text-muted">フォルダが移動または削除された可能性があります。</p>
        <button onClick={() => props.onPlace({ kind: 'start', project: null, ref: null })} className="mt-4 rounded-lg bg-accent px-4 py-2 text-accent-fg">プロジェクトを選ぶ</button>
      </div> : <Suspense fallback={<p className="p-4 text-sm text-muted">読み込み中…</p>}><View {...props} actions={actions} /></Suspense>}
    </div>
  </section>
}

function View(props: PaneProps & { actions: HTMLElement | null }) {
  const { tab, shell, width, visible, focused, wide } = props
  const project = tab.project
  if (tab.kind === 'start') return <Finder key={project ?? ''} shell={shell} project={project} autoFocus={focused && wide} onOpen={(place, how) => { shell.open(place, how, tab.id) }} />
  if (tab.kind === 'chat') return <ChatView key={tab.ref ?? 'new'} tab={tab} shell={shell} width={width} visible={visible} active={focused && visible} context={props.context} onContextUsed={props.onContextUsed}
    actions={props.actions} onPlace={props.onPlace} />
  if (!project) return null
  if (tab.kind === 'file') return <DocsView key={project} project={project} path={tab.ref} jump={props.jump} width={width} visible={visible} shell={shell}
    onPath={(path) => props.onPlace({ kind: 'file', project, ref: path })} onMoved={props.onMoved}
    onDirty={(dirty) => props.onDirty(tab.id, dirty)} onAskAi={(pack) => shell.askAi(pack, tab.id)} />
  if (tab.kind === 'graph') return <GraphView key={project} project={project} runId={tab.ref} width={width} visible={visible} shell={shell} tabId={tab.id}
    onRun={(id, replace) => props.onPlace({ kind: 'graph', project, ref: id }, replace)} />
  if (tab.kind === 'git') return <GitPanel key={project} project={project} canEdit={!!shell.config?.allow_file_edit} wide={width >= 720} visible={visible}
    onChanged={() => { void shell.refreshProjects() }} onOpenFile={(path) => shell.openFile({ project, path }, tab.id)} />
  if (tab.kind === 'terminal') return <TerminalPanel key={project} project={project} />
  return <ScriptsPanel key={project} project={project} onAskAi={(pack) => shell.askAi(pack, tab.id)} />
}

/** The line between two panes: drag it or use the arrow keys; double click makes both halves equal. */
export function Divider({ dir, at, ratio, size, onRatio }: {
  dir: 'row' | 'col'; at: Rect; ratio: number; size: { width: number; height: number }; onRatio: (ratio: number) => void
}) {
  const [active, setActive] = useState(false)
  const row = dir === 'row'
  const style = row ? { left: percent(at.x + at.w * ratio), top: percent(at.y), height: percent(at.h) } : { top: percent(at.y + at.h * ratio), left: percent(at.x), width: percent(at.w) }
  const grip = useRef<HTMLDivElement>(null)
  return <div ref={grip} role="separator" tabIndex={0} aria-label="分割の幅" aria-orientation={row ? 'vertical' : 'horizontal'} aria-valuenow={Math.round(ratio * 100)} aria-valuemin={15} aria-valuemax={85}
    style={style}
    onPointerDown={(event) => { if (event.button === 0) { event.preventDefault(); event.currentTarget.setPointerCapture(event.pointerId); setActive(true) } }}
    onPointerMove={(event) => {
      if (!active) return
      const box = grip.current!.parentElement!.getBoundingClientRect()
      onRatio(row ? ((event.clientX - box.left) / size.width - at.x) / at.w : ((event.clientY - box.top) / size.height - at.y) / at.h)
    }}
    onPointerUp={() => setActive(false)} onPointerCancel={() => setActive(false)} onDoubleClick={() => onRatio(0.5)}
    onKeyDown={(event) => {
      const step = { ArrowLeft: row ? -0.05 : 0, ArrowRight: row ? 0.05 : 0, ArrowUp: row ? 0 : -0.05, ArrowDown: row ? 0 : 0.05 }[event.key]
      if (step) { event.preventDefault(); onRatio(ratio + step) }
    }}
    className={`group absolute z-20 touch-none outline-none ${row ? '-ml-1.5 w-3 cursor-col-resize' : '-mt-1.5 h-3 cursor-row-resize'}`}>
    <span aria-hidden className={`absolute transition-colors ${row ? 'inset-y-0 left-1/2 w-0.5 -translate-x-1/2' : 'inset-x-0 top-1/2 h-0.5 -translate-y-1/2'} ${active ? 'bg-accent' : 'group-hover:bg-accent/60 group-focus-visible:bg-accent'}`} />
  </div>
}

const half: Record<Side, string> = { left: 'inset-y-0 left-0 w-1/2', right: 'inset-y-0 right-0 w-1/2', top: 'inset-x-0 top-0 h-1/2', bottom: 'inset-x-0 bottom-0 h-1/2', center: 'inset-0' }

/** While a tab is dragged, covers the panes (editors and PDFs would swallow the drag) and shows where it would go. */
export function DropZones({ panes, full, onDrop }: { panes: { tab: string; rect: Rect }[]; full: boolean; onDrop: (pane: string, side: Side) => void }) {
  const [over, setOver] = useState<{ pane: string; side: Side } | null>(null)
  const side = (event: React.DragEvent): Side => {
    if (full) return 'center'
    const box = event.currentTarget.getBoundingClientRect()
    const [x, y] = [(event.clientX - box.left) / box.width, (event.clientY - box.top) / box.height]
    const nearest = ([['left', x], ['right', 1 - x], ['top', y], ['bottom', 1 - y]] as [Side, number][]).reduce((a, b) => b[1] < a[1] ? b : a)
    return nearest[1] < 0.28 ? nearest[0] : 'center'
  }
  return <>{panes.map(({ tab, rect }) => <div key={tab} data-drop={tab} style={{ left: percent(rect.x), top: percent(rect.y), width: percent(rect.w), height: percent(rect.h) }} className="absolute z-30"
    onDragOver={(event) => {
      if (!event.dataTransfer.types.includes(TAB_DRAG)) return
      event.preventDefault()
      const next = side(event)
      if (over?.pane !== tab || over.side !== next) setOver({ pane: tab, side: next })
    }}
    onDragLeave={() => setOver(null)}
    onDrop={(event) => { event.preventDefault(); onDrop(tab, side(event)) }}>
    {over?.pane === tab && <span className={`pointer-events-none absolute m-1 rounded-xl border-2 border-accent bg-accent/15 ${half[over.side]}`} />}
  </div>)}</>
}
