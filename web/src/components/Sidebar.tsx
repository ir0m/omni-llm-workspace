/** The user's spaces and their tabs (vertical, like Arc): the only place that lists what is open. */
import { useState } from 'react'
import { PanelsTopLeft, ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Check, ChevronRight, Columns2, CopyPlus, Folder as FolderIcon, FolderOutput, FolderPlus, KeyRound, Layers, LogOut, MoreHorizontal, PanelLeftClose, Pencil, Plus, Rows2, Search, Settings, ShieldAlert, Square, Trash2, Undo2, X } from 'lucide-react'
import type { InboxApproval } from '../api'
import { COLORS, MAX_PANES, type Folder, type Node, type Side, type Space, type State, type Tab } from '../spaces'
import { Resizer, SIDEBAR, widthVar } from '../resize'
import { below, copyOf, dropSide, HALF, KIND, Menu, MenuItem, MenuLine, shortName, type Point } from './ui'

export const DOT: Record<string, string> = {
  indigo: 'bg-indigo-500', sky: 'bg-sky-500', emerald: 'bg-emerald-500', amber: 'bg-amber-500', rose: 'bg-rose-500', violet: 'bg-violet-500',
}
const COLOR_NAME: Record<string, string> = { indigo: '藍', sky: '水色', emerald: '緑', amber: '黄', rose: '赤', violet: '紫' }
export const TAB_DRAG = 'application/x-omni-tab'
const FOLDER_DRAG = 'application/x-omni-folder'
const SPACE_DRAG = 'application/x-omni-space'

// Which folders are closed is up to this browser
const CLOSED = 'omni.closedFolders'
function rememberedClosed(): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem(CLOSED) ?? '[]') as string[]) } catch { return new Set() }
}
/** Dragging needs a mouse; without one the menus offer to move things. */
const touchOnly = () => window.matchMedia('(hover: none)').matches

export type TabActions = {
  show: (id: string) => void
  close: (id: string) => void
  closeOthers: (id: string) => void
  split: (id: string, side: 'right' | 'bottom') => void
  move: (id: string, space: string, before?: string, folder?: string | null) => void
  unsplit: (id: string) => void
  unsplitAll: () => void
  dock: (id: string, pane: string, side: Side) => void
  /** Gives back the new folder */
  addFolder: (tab?: string) => string
  renameFolder: (id: string, name: string) => void
  removeFolder: (id: string) => void
  closeFolder: (id: string) => void
  moveFolder: (id: string, before?: string) => void
  drag: (id: string | null) => void
  rename: (id: string, name: string) => void
  duplicate: (id: string) => void
}

type Props = {
  state: State
  shown: string[]
  focus: string
  titles: (tab: Tab) => string
  busy: (tab: Tab) => 'waiting' | 'running' | null
  unsaved: Set<string>
  approvals: InboxApproval[]
  actions: TabActions
  wide: boolean
  open: boolean
  onClose: () => void
  collapsed: boolean
  onCollapse: () => void
  width: number
  onWidth: (width: number) => void
  onResetWidth: () => void
  dragged: string | null
  notice: string | null
  onSearch: () => void
  onMissions: () => void
  onNewTab: () => void
  /** null: nothing to take back */
  onUndo: (() => void) | null
  onApproval: (item: InboxApproval) => void
  onSpace: (id: string) => void
  onAddSpace: () => string
  onEditSpace: (id: string, patch: { name?: string; color?: string }) => void
  onRemoveSpace: (id: string) => void
  onMoveSpace: (id: string, before?: string) => void
  onSettings: (() => void) | null
  onPasskeys: () => void
  onSignOut: () => void
}

export default function Sidebar(props: Props) {
  const { state, wide, actions } = props
  const space = state.spaces.find((item) => item.id === state.current)!
  const [spaceMenu, setSpaceMenu] = useState<{ at: Point; id: string } | null>(null)
  const chosen = state.spaces.findIndex((item) => item.id === spaceMenu?.id)
  const target = state.spaces[chosen]
  const [folderName, setFolderName] = useState<string | null>(null)
  const [closed, setClosed] = useState(rememberedClosed)
  const [appMenu, setAppMenu] = useState<Point | null>(null)
  const [naming, setNaming] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [dropDot, setDropDot] = useState<{ id: string; as: 'into' | 'before' | 'after' } | null>(null)
  // A space for one project needs its name only once; mixed ones show it on every tab
  const mixed = new Set(space.tabs.map((tab) => tab.project).filter(Boolean)).size > 1
  const hidden = wide ? props.collapsed : !props.open

  const rename = (item: Space) => { setSpaceMenu(null); if (item.id !== space.id) props.onSpace(item.id); setName(item.name); setNaming(item.id) }
  const folders = space.folders ?? []
  const toggle = (id: string, close: boolean) => {
    const next = new Set(closed)
    if (close) next.add(id); else next.delete(id)
    setClosed(next)
    try { localStorage.setItem(CLOSED, JSON.stringify([...next])) } catch { /* storage disabled or full */ }
  }
  const addFolder = (tab?: string) => setFolderName(actions.addFolder(tab))
  const rows = (tabs: Tab[], visible = tabs) => visible.map((tab) => {
    const index = tabs.indexOf(tab)
    return <TabRow key={tab.id} {...props} tab={tab} above={tabs[index - 1]?.id} next={tabs[index + 1]?.id} afterNext={tabs[index + 2]?.id}
      group={tabs} mixed={mixed} space={space} onAddFolder={addFolder} />
  })
  const root = state.layouts[space.id].root
  const spaceDrag = (event: React.DragEvent, id: string) => {
    if (event.dataTransfer.types.includes(TAB_DRAG)) return { id, as: 'into' as const }
    if (!event.dataTransfer.types.includes(SPACE_DRAG)) return null
    const rect = event.currentTarget.getBoundingClientRect()
    return { id, as: event.clientX < rect.left + rect.width / 2 ? 'before' as const : 'after' as const }
  }
  const named = () => {
    if (naming && name.trim()) props.onEditSpace(naming, { name: name.trim().slice(0, 60) })
    setNaming(null)
  }

  return <>
    {!wide && props.open && <div className="fixed inset-0 z-30 bg-black/40" onClick={props.onClose} aria-hidden />}
    <aside data-irom="omni" aria-label="スペースとタブ" inert={hidden} style={widthVar('sidebar', props.width)}
      className={wide ? `relative flex w-[var(--sidebar-w)] shrink-0 flex-col border-r border-border bg-surface ${props.collapsed ? 'hidden' : 'ir-rail'}`
        : `ir-rail fixed inset-y-0 left-0 z-40 flex w-[19rem] max-w-[85vw] flex-col border-r border-border bg-surface pt-[env(safe-area-inset-top)] transition-transform ${props.open ? '' : '-translate-x-full'}`}>
      <div className="ir-brand"><PanelsTopLeft aria-hidden />Workspace</div>
      <div className="flex items-center gap-2 px-3 pb-2">
        <button onClick={props.onSearch} aria-label="検索・移動" className="ir-field flex min-w-0 flex-1 items-center gap-2 rounded-lg border border-border bg-bg px-2.5 py-2 text-left text-sm text-muted hover:text-fg">
          <Search className="size-4 shrink-0" aria-hidden /><span className="flex-1 truncate">検索・移動</span><kbd className="hidden font-sans text-xs md:inline">Ctrl K</kbd>
        </button>
        <button onClick={wide ? props.onCollapse : props.onClose} aria-label={wide ? 'サイドバーを隠す' : 'サイドバーを閉じる'} title={wide ? 'サイドバーを隠す' : undefined}
          className="shrink-0 rounded-lg p-2 text-muted hover:text-fg">{wide ? <PanelLeftClose className="size-4" aria-hidden /> : <X className="size-4" aria-hidden />}</button>
      </div>
      <div className="px-3 pb-2">
        <button onClick={props.onMissions} className="ir-item w-full">
          <Layers className="size-4 shrink-0 text-accent" aria-hidden />
          <span className="truncate">ミッション（複数プロジェクト）</span>
        </button>
      </div>

      {props.notice && <p role="status" className="mx-2.5 mb-1.5 rounded-lg border border-border p-2 text-xs text-muted">{props.notice}</p>}
      {props.approvals.length > 0 && <section aria-label="判断待ち" className="mx-2.5 my-1.5 rounded-lg border border-warn/40 bg-warn/10 p-1.5 text-xs">
        <p className="mb-0.5 flex items-center gap-1.5 px-1 font-semibold text-warn"><ShieldAlert className="size-3.5 shrink-0" aria-hidden />判断待ち {props.approvals.length}件</p>
        {props.approvals.map((item) => <button key={item.request_id} onClick={() => props.onApproval(item)}
          className="flex w-full items-center gap-2 rounded px-1 py-1.5 text-left hover:bg-bg/70">
          <span className="min-w-0 flex-1 truncate">{item.conversation_title || '無題の会話'}</span><span className="shrink-0 font-medium text-accent">開いて判断</span>
        </button>)}
      </section>}

      <div className="flex items-center gap-2 px-3.5 pb-1 pt-2">
        <span className={`size-2.5 shrink-0 rounded-full ${DOT[space.color] ?? DOT.indigo}`} aria-hidden />
        {naming === space.id ? <input autoFocus aria-label="スペースの名前" value={name} maxLength={60} onChange={(event) => setName(event.target.value)} onBlur={named}
          onFocus={(event) => event.currentTarget.select()}
          onKeyDown={(event) => {
            event.stopPropagation()
            if (event.key === 'Enter' && !event.nativeEvent.isComposing && event.keyCode !== 229) named()
            if (event.key === 'Escape') setNaming(null)
          }} className="min-w-0 flex-1 rounded border border-accent bg-bg px-1.5 py-0.5 text-sm outline-none" />
          : <h2 onDoubleClick={() => rename(space)} title={space.name} className="min-w-0 flex-1 truncate text-sm font-semibold">{space.name}</h2>}
        <button onClick={props.onUndo ?? undefined} disabled={!props.onUndo} aria-label="配置を元に戻す" title="配置を元に戻す（Alt+Z）" className="shrink-0 rounded p-1 text-muted hover:text-fg disabled:opacity-30"><Undo2 className="size-4" aria-hidden /></button>
        <button onClick={(event) => setSpaceMenu({ at: below(event.currentTarget), id: space.id })} aria-label="スペースの操作" className="shrink-0 rounded p-1 text-muted hover:text-fg"><MoreHorizontal className="size-4" aria-hidden /></button>
      </div>

      {wide && typeof root !== 'string' && <section aria-label="分割" className="mx-2 mb-2 rounded-xl border border-border bg-bg/60 p-1.5">
        <SplitMap {...props} node={root} />
        <button onClick={actions.unsplitAll} className="mt-1 flex w-full items-center justify-center gap-1.5 rounded-lg px-2 py-1 text-xs text-muted hover:bg-raised hover:text-fg">
          <Square className="size-3.5" aria-hidden />分割をすべて解除</button>
      </section>}

      <nav aria-label="タブ" className="scroll-stable min-h-0 flex-1 overflow-y-auto px-3 pb-2">
        <ul onDragOver={(event) => { if (event.dataTransfer.types.includes(TAB_DRAG)) event.preventDefault() }}
          onDrop={(event) => { const id = event.dataTransfer.getData(TAB_DRAG); if (id) { event.preventDefault(); actions.move(id, space.id) } }}>
          {folders.map((folder, index) => {
            const inside = space.tabs.filter((tab) => tab.folder === folder.id)
            // What is on the screen stays in the list, also in a closed folder
            const shut = closed.has(folder.id)
            const visible = shut ? inside.filter((tab) => props.shown.includes(tab.id)) : inside
            return <FolderRow key={folder.id} folder={folder} above={folders[index - 1]?.id} next={folders[index + 1]?.id} afterNext={folders[index + 2]?.id} space={space} actions={actions}
              count={inside.length} shut={shut} onToggle={() => toggle(folder.id, !shut)} waiting={shut && inside.some((tab) => !visible.includes(tab) && props.busy(tab) === 'waiting')}
              naming={folderName === folder.id} onNaming={(on) => setFolderName(on ? folder.id : null)}>{rows(inside, visible)}</FolderRow>
          })}
          {rows(space.tabs.filter((tab) => !tab.folder))}
        </ul>
        <div className="mt-1 flex items-center gap-1">
          <button onClick={props.onNewTab} title="新しいタブ（Alt+N）" className="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm text-muted hover:bg-raised/60 hover:text-fg">
            <Plus className="size-4 shrink-0" aria-hidden />新しいタブ</button>
          <button onClick={() => addFolder()} aria-label="タブのフォルダを作る" title="タブのフォルダを作る" className="shrink-0 rounded-lg p-2 text-muted hover:bg-raised/60 hover:text-fg"><FolderPlus className="size-4" aria-hidden /></button>
        </div>
      </nav>

      <div className="ir-footer flex items-center gap-1 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
        <div role="group" aria-label="スペース" className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto">
          {state.spaces.map((item, index) => <button key={item.id} draggable onDragStart={(event) => { event.dataTransfer.setData(SPACE_DRAG, item.id); event.dataTransfer.effectAllowed = 'move' }}
            onContextMenu={(event) => { event.preventDefault(); setSpaceMenu({ at: { x: event.clientX, y: event.clientY }, id: item.id }) }} onClick={() => props.onSpace(item.id)} aria-label={`スペース: ${item.name}`} title={item.name} aria-pressed={item.id === space.id}
            onDragOver={(event) => { const drop = spaceDrag(event, item.id); if (drop) { event.preventDefault(); setDropDot(drop) } }}
            onDragLeave={() => setDropDot(null)}
            onDrop={(event) => {
              const drop = spaceDrag(event, item.id)
              setDropDot(null)
              if (!drop) return
              event.preventDefault()
              if (drop.as === 'into') actions.move(event.dataTransfer.getData(TAB_DRAG), item.id)
              else props.onMoveSpace(event.dataTransfer.getData(SPACE_DRAG), drop.as === 'before' ? item.id : state.spaces[index + 1]?.id)
            }}
            className={`relative flex size-8 shrink-0 items-center justify-center rounded-lg ${dropDot?.id === item.id && dropDot.as === 'into' ? 'bg-accent/25' : item.id === space.id ? 'bg-raised' : 'hover:bg-raised/60'}`}>
            {dropDot?.id === item.id && dropDot.as !== 'into' && <span aria-hidden className={`absolute inset-y-1 w-0.5 rounded bg-accent ${dropDot.as === 'before' ? 'left-0' : 'right-0'}`} />}
            <span className={`rounded-full ${DOT[item.color] ?? DOT.indigo} ${item.id === space.id ? 'size-3' : 'size-2.5 opacity-60'}`} aria-hidden />
          </button>)}
          <button onClick={() => { const id = props.onAddSpace(); setName('新しいスペース'); setNaming(id) }} aria-label="スペースを追加" title="スペースを追加"
            className="flex size-8 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-raised/60 hover:text-fg"><Plus className="size-4" aria-hidden /></button>
        </div>
        <button onClick={(event) => { const rect = event.currentTarget.getBoundingClientRect(); setAppMenu({ x: rect.left, y: rect.top - 140 }) }} aria-label="設定メニュー" title="設定"
          className="shrink-0 rounded-lg p-2 text-muted hover:text-fg"><Settings className="size-4" aria-hidden /></button>
      </div>
    </aside>
    {wide && !props.collapsed && <Resizer label="サイドバーの幅" edge="right" width={props.width} limits={SIDEBAR} onChange={props.onWidth} onReset={props.onResetWidth} />}

    {spaceMenu && target && <Menu at={spaceMenu.at} label="スペースの操作" onClose={() => setSpaceMenu(null)}>
      <MenuItem icon={Pencil} label="名前を変更" onClick={() => rename(target)} />
      <div role="group" aria-label="色" className="flex gap-1 px-2 py-1.5">
        {COLORS.map((color) => <button key={color} aria-label={`色: ${COLOR_NAME[color]}`} aria-pressed={target.color === color} onClick={() => { setSpaceMenu(null); props.onEditSpace(target.id, { color }) }}
          className="flex size-8 items-center justify-center rounded-lg hover:bg-raised"><span className={`flex size-5 items-center justify-center rounded-full ${DOT[color]}`}>{target.color === color && <Check className="size-3.5 text-white" aria-hidden />}</span></button>)}
      </div>
      <MenuLine />
      <MenuItem icon={ArrowLeft} label="左へ移動" disabled={chosen < 1} onClick={() => { setSpaceMenu(null); props.onMoveSpace(target.id, state.spaces[chosen - 1].id) }} />
      <MenuItem icon={ArrowRight} label="右へ移動" disabled={chosen === state.spaces.length - 1} onClick={() => { setSpaceMenu(null); props.onMoveSpace(target.id, state.spaces[chosen + 2]?.id) }} />
      <MenuLine />
      <MenuItem icon={Trash2} label="スペースを削除" danger disabled={state.spaces.length < 2} onClick={() => {
        setSpaceMenu(null)
        if (window.confirm(`スペース「${target.name}」と、そのタブ ${target.tabs.length} 個を閉じますか？会話やファイルは消えません。`)) props.onRemoveSpace(target.id)
      }} />
    </Menu>}
    {appMenu && <Menu at={appMenu} label="設定メニュー" onClose={() => setAppMenu(null)}>
      {props.onSettings && <MenuItem icon={Settings} label="設定" onClick={() => { setAppMenu(null); props.onSettings!() }} />}
      <MenuItem icon={KeyRound} label="パスキー" onClick={() => { setAppMenu(null); props.onPasskeys() }} />
      <MenuLine />
      <MenuItem icon={LogOut} label="ログアウト" onClick={() => { setAppMenu(null); props.onSignOut() }} />
    </Menu>}
  </>
}

function TabRow({ tab, above, next, afterNext, group, mixed, space, state, shown, focus, titles, busy, unsaved, actions, wide, onAddFolder }: Props & {
  tab: Tab; above?: string; next?: string; afterNext?: string; group: Tab[]; mixed: boolean; space: Space; onAddFolder: (tab: string) => void
}) {
  const [menu, setMenu] = useState<Point | null>(null)
  const [drop, setDrop] = useState<'before' | 'after' | null>(null)
  const [name, setName] = useState<string | null>(null)
  const { icon: Icon } = KIND[tab.kind]
  const title = titles(tab)
  const working = busy(tab)
  const visible = shown.includes(tab.id)
  const folder = tab.folder ?? null
  const inSplit = visible && shown.length > 1
  const project = tab.project && tab.kind !== 'start' && mixed ? shortName(copyOf(tab.project) ?? tab.project) : null
  const run = (action: () => void) => () => { setMenu(null); action() }
  const rename = () => setName(title)
  const named = () => {
    // Left as it was: the automatic name stays automatic
    if (name !== null && name.trim() !== title) actions.rename(tab.id, name)
    setName(null)
  }
  if (name !== null) return <li className="mb-0.5 flex items-center gap-2.5 rounded-lg bg-bg px-2.5 py-1 ring-1 ring-accent">
    <Icon className="size-4 shrink-0 text-accent" aria-hidden />
    <input autoFocus aria-label="タブの名前" value={name} maxLength={60} placeholder="空にすると自動の名前" onChange={(event) => setName(event.target.value)} onBlur={named}
      onFocus={(event) => event.currentTarget.select()}
      onKeyDown={(event) => {
        event.stopPropagation()
        if (event.key === 'Enter' && !event.nativeEvent.isComposing && event.keyCode !== 229) named()
        if (event.key === 'Escape') setName(null)
      }} className="min-w-0 flex-1 bg-transparent py-1 text-sm outline-none" />
  </li>
  return <li draggable onDragStart={(event) => {
      event.dataTransfer.setData(TAB_DRAG, tab.id)
      event.dataTransfer.effectAllowed = 'move'
      // Changing the page inside dragstart cancels the drag in Chromium
      window.setTimeout(() => actions.drag(tab.id), 0)
    }} onDragEnd={() => actions.drag(null)}
    onDragOver={(event) => {
      if (!event.dataTransfer.types.includes(TAB_DRAG)) return
      event.preventDefault()
      const rect = event.currentTarget.getBoundingClientRect()
      setDrop(event.clientY < rect.top + rect.height / 2 ? 'before' : 'after')
    }} onDragLeave={() => setDrop(null)}
    onDrop={(event) => {
      const id = event.dataTransfer.getData(TAB_DRAG)
      const side = drop
      setDrop(null)
      if (!id) return
      event.preventDefault()
      event.stopPropagation()
      actions.move(id, space.id, side === 'before' ? tab.id : next === id ? afterNext : next, folder)
    }}
    onContextMenu={(event) => { event.preventDefault(); setMenu({ x: event.clientX, y: event.clientY }) }}
    className={`group relative mb-0.5 flex items-center rounded-lg ${tab.id === focus ? 'bg-raised' : visible ? 'bg-raised' : 'hover:bg-raised/60'}`}>
    {drop && <span aria-hidden className={`absolute inset-x-1 h-0.5 rounded bg-accent ${drop === 'before' ? '-top-0.5' : '-bottom-0.5'}`} />}
    <button onClick={() => actions.show(tab.id)} onDoubleClick={() => { if (wide) rename() }} onAuxClick={(event) => { if (event.button === 1) actions.close(tab.id) }}
      onKeyDown={(event) => {
        if (!event.altKey || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return
        event.preventDefault()
        const row = event.currentTarget
        if (event.key === 'ArrowUp' ? above : next) actions.move(tab.id, space.id, event.key === 'ArrowUp' ? above : afterNext, folder)
        window.requestAnimationFrame(() => row.focus())  // moving the row takes the focus away
      }} aria-current={tab.id === focus ? 'page' : undefined}
      title={tab.project ? `${title}（${tab.project}）` : title} className="ir-item min-w-0 flex-1">
      <Icon className={`size-4 shrink-0 ${tab.id === focus ? 'text-accent' : 'text-muted'}`} aria-hidden />
      <span className="min-w-0 flex-1"><span className="block truncate">{title}</span>
        {project && <span className="block truncate text-xs text-muted">{project}</span>}</span>
      {working && <span className={`size-2 shrink-0 animate-pulse rounded-full ${working === 'waiting' ? 'bg-warn' : 'bg-accent'}`} aria-label={working === 'waiting' ? '判断待ち' : '実行中'} />}
      {unsaved.has(tab.id) && <span className="shrink-0 text-xs text-warn" aria-label="未保存">●</span>}
    </button>
    {wide && !inSplit && <button onClick={() => actions.split(tab.id, 'right')} aria-label={visible ? `「${title}」の右に分割` : `「${title}」を右に並べる`} title={visible ? '右に分割' : '右に並べる'}
      className="hidden shrink-0 rounded p-1 text-muted hover:text-fg focus-visible:block group-hover:block"><Columns2 className="size-4" aria-hidden /></button>}
    <button onClick={(event) => setMenu(below(event.currentTarget))} aria-label={`タブ「${title}」の操作`}
      className={`shrink-0 rounded p-1 text-muted hover:text-fg focus-visible:block ${wide && !menu ? 'hidden group-hover:block' : ''}`}><MoreHorizontal className="size-4" aria-hidden /></button>
    <button onClick={() => actions.close(tab.id)} aria-label={`タブ「${title}」を閉じる`} title="閉じる（Alt+W）"
      className={`mr-1 shrink-0 rounded p-1 text-muted hover:text-fg focus-visible:block ${wide ? 'hidden group-hover:block' : ''}`}><X className="size-4" aria-hidden /></button>
    {menu && <Menu at={menu} label={`タブ「${title}」の操作`} onClose={() => setMenu(null)}>
      {wide && <MenuItem icon={Columns2} label={visible ? '右に分割' : '右に並べる'} disabled={visible && shown.length >= MAX_PANES} onClick={run(() => actions.split(tab.id, 'right'))} />}
      {wide && <MenuItem icon={Rows2} label={visible ? '下に分割' : '下に並べる'} disabled={visible && shown.length >= MAX_PANES} onClick={run(() => actions.split(tab.id, 'bottom'))} />}
      {wide && inSplit && <MenuItem icon={Square} label="分割から外す" onClick={run(() => actions.unsplit(tab.id))} />}
      <MenuItem icon={Pencil} label="名前を変更" onClick={run(rename)} />
      <MenuItem icon={CopyPlus} label="新しいタブに複製" onClick={run(() => actions.duplicate(tab.id))} />
      {touchOnly() && <MenuItem icon={ArrowUp} label="上へ移動" disabled={!above} onClick={run(() => actions.move(tab.id, space.id, above, folder))} />}
      {touchOnly() && <MenuItem icon={ArrowDown} label="下へ移動" disabled={!next} onClick={run(() => actions.move(tab.id, space.id, afterNext, folder))} />}
      <MenuLine />
      {(space.folders ?? []).filter((item) => item.id !== tab.folder).map((item) => <MenuItem key={item.id} icon={FolderIcon} label={`「${item.name}」に入れる`} onClick={run(() => actions.move(tab.id, space.id, undefined, item.id))} />)}
      <MenuItem icon={FolderPlus} label="新しいフォルダに入れる" onClick={run(() => onAddFolder(tab.id))} />
      {tab.folder && <MenuItem icon={FolderOutput} label="フォルダから出す" onClick={run(() => actions.move(tab.id, space.id))} />}
      {state.spaces.length > 1 && <MenuLine />}
      {state.spaces.filter((item) => item.id !== space.id).map((item) => <MenuItem key={item.id} label={`「${item.name}」へ移す`} onClick={run(() => actions.move(tab.id, item.id))}
        icon={() => <span className={`mx-0.5 size-3 shrink-0 rounded-full ${DOT[item.color] ?? DOT.indigo}`} />} />)}
      <MenuLine />
      <MenuItem icon={X} label="閉じる" hint="Alt W" onClick={run(() => actions.close(tab.id))} />
      <MenuItem label="ほかのタブを閉じる" disabled={group.length < 2} onClick={run(() => actions.closeOthers(tab.id))} />
    </Menu>}
  </li>
}

/** A folder of tabs: click it to open or close it, drop tabs on it, drag it to reorder. */
function FolderRow({ folder, above, next, afterNext, space, actions, count, shut, onToggle, waiting, naming, onNaming, children }: {
  folder: Folder; above?: string; next?: string; afterNext?: string; space: Space; actions: TabActions; count: number; shut: boolean; onToggle: () => void; waiting: boolean
  naming: boolean; onNaming: (on: boolean) => void; children: React.ReactNode
}) {
  const [menu, setMenu] = useState<Point | null>(null)
  const [drop, setDrop] = useState<'into' | 'before' | 'after' | null>(null)
  const run = (action: () => void) => () => { setMenu(null); action() }
  const aim = (event: React.DragEvent) => {
    if (event.dataTransfer.types.includes(TAB_DRAG)) return 'into' as const
    if (!event.dataTransfer.types.includes(FOLDER_DRAG)) return null
    const rect = event.currentTarget.getBoundingClientRect()
    return event.clientY < rect.top + rect.height / 2 ? 'before' as const : 'after' as const
  }
  return <li className="mb-0.5">
    {naming ? <div className="flex items-center gap-2 rounded-lg bg-bg px-2.5 py-1 ring-1 ring-accent">
      <FolderIcon className="size-4 shrink-0 text-accent" aria-hidden />
      <input autoFocus aria-label="フォルダの名前" defaultValue={folder.name} maxLength={60} onFocus={(event) => event.currentTarget.select()}
        onBlur={(event) => { actions.renameFolder(folder.id, event.currentTarget.value); onNaming(false) }}
        onKeyDown={(event) => {
          event.stopPropagation()
          if (event.key === 'Enter' && !event.nativeEvent.isComposing && event.keyCode !== 229) event.currentTarget.blur()
          if (event.key === 'Escape') { event.currentTarget.value = folder.name; event.currentTarget.blur() }
        }} className="min-w-0 flex-1 bg-transparent py-1 text-sm outline-none" />
    </div> : <div draggable onDragStart={(event) => { event.dataTransfer.setData(FOLDER_DRAG, folder.id); event.dataTransfer.effectAllowed = 'move' }}
      onDragOver={(event) => { const where = aim(event); if (where) { event.preventDefault(); setDrop(where) } }} onDragLeave={() => setDrop(null)}
      onDrop={(event) => {
        const where = aim(event)
        setDrop(null)
        if (!where) return
        event.preventDefault()
        event.stopPropagation()
        if (where === 'into') { actions.move(event.dataTransfer.getData(TAB_DRAG), space.id, undefined, folder.id); return }
        const id = event.dataTransfer.getData(FOLDER_DRAG)
        actions.moveFolder(id, where === 'before' ? folder.id : next === id ? afterNext : next)
      }}
      onContextMenu={(event) => { event.preventDefault(); setMenu({ x: event.clientX, y: event.clientY }) }}
      className={`group relative flex items-center rounded-lg ${drop === 'into' ? 'bg-accent/20 ring-1 ring-accent' : 'hover:bg-raised/60'}`}>
      {(drop === 'before' || drop === 'after') && <span aria-hidden className={`absolute inset-x-1 h-0.5 rounded bg-accent ${drop === 'before' ? '-top-0.5' : '-bottom-0.5'}`} />}
      <button onClick={onToggle} aria-expanded={!shut} aria-label={`フォルダ「${folder.name}」（${count}）`} title={folder.name} className="flex min-w-0 flex-1 items-center gap-1.5 rounded-lg px-1.5 py-2 text-left text-sm font-medium text-muted hover:text-fg">
        <ChevronRight className={`size-3.5 shrink-0 transition-transform ${shut ? '' : 'rotate-90'}`} aria-hidden />
        <FolderIcon className="size-4 shrink-0" aria-hidden />
        <span className="min-w-0 truncate">{folder.name}</span>
        <span className="shrink-0 text-xs font-normal tabular-nums">{count}</span>
        {waiting && <span className="size-2 shrink-0 animate-pulse rounded-full bg-warn" aria-label="判断待ち" />}
      </button>
      <button onClick={(event) => setMenu(below(event.currentTarget))} aria-label={`フォルダ「${folder.name}」の操作`} className="mr-1 shrink-0 rounded p-1 text-muted hover:text-fg"><MoreHorizontal className="size-4" aria-hidden /></button>
    </div>}
    {menu && <Menu at={menu} label={`フォルダ「${folder.name}」の操作`} onClose={() => setMenu(null)}>
      <MenuItem icon={Pencil} label="名前を変更" onClick={run(() => onNaming(true))} />
      {touchOnly() && <MenuItem icon={ArrowUp} label="上へ移動" disabled={!above} onClick={run(() => actions.moveFolder(folder.id, above))} />}
      {touchOnly() && <MenuItem icon={ArrowDown} label="下へ移動" disabled={!next} onClick={run(() => actions.moveFolder(folder.id, afterNext))} />}
      <MenuLine />
      <MenuItem icon={FolderOutput} label="フォルダを解除（タブは残す）" onClick={run(() => actions.removeFolder(folder.id))} />
      <MenuItem icon={X} label={count ? `フォルダとタブ ${count} 個を閉じる` : 'フォルダを閉じる'} onClick={run(() => actions.closeFolder(folder.id))} />
    </Menu>}
    <ul className={`ml-3 border-l border-border pl-1 ${count ? 'mt-0.5' : ''}`}>{children}</ul>
  </li>
}

/** The split of the screen in small, with what can be done to each part. */
function SplitMap({ node, ...props }: Props & { node: Node }) {
  if (typeof node === 'string') return <SplitCell {...props} id={node} />
  const row = node.dir === 'row'
  // Close to the real sizes, but every part stays wide enough to use
  const share = Math.min(0.62, Math.max(0.38, node.ratio))
  return <div className={`flex min-w-0 flex-1 gap-1 ${row ? '' : 'flex-col'}`}>
    {[node.a, node.b].map((part, index) => <div key={index} style={{ flex: row ? `${index ? 1 - share : share} 1 0` : '1 1 auto' }} className="flex min-w-0"><SplitMap {...props} node={part} /></div>)}
  </div>
}

function SplitCell({ id, state, shown, focus, titles, actions }: Props & { id: string }) {
  const [drop, setDrop] = useState<Side | null>(null)
  const tab = state.spaces.find((space) => space.id === state.current)!.tabs.find((item) => item.id === id)!
  const title = titles(tab)
  const { icon: Icon } = KIND[tab.kind]
  const full = shown.length >= MAX_PANES
  const aim = (event: React.DragEvent) => dropSide(event, full && !shown.includes(event.dataTransfer.getData(TAB_DRAG)))
  const button = 'rounded p-1 text-muted hover:bg-raised hover:text-fg disabled:opacity-30'
  return <div draggable data-split={id} onDragStart={(event) => {
      event.dataTransfer.setData(TAB_DRAG, id)
      event.dataTransfer.effectAllowed = 'move'
      window.setTimeout(() => actions.drag(id), 0)
    }} onDragEnd={() => actions.drag(null)}
    onDragOver={(event) => { if (event.dataTransfer.types.includes(TAB_DRAG)) { event.preventDefault(); setDrop(dropSide(event, full)) } }} onDragLeave={() => setDrop(null)}
    onDrop={(event) => {
      const dragged = event.dataTransfer.getData(TAB_DRAG)
      setDrop(null)
      if (!dragged) return
      event.preventDefault()
      actions.dock(dragged, id, aim(event))
    }}
    className={`relative flex min-w-0 flex-1 flex-col rounded-lg border ${id === focus ? 'border-accent/60 bg-bg shadow-sm' : 'border-border bg-surface'}`}>
    {drop && <span aria-hidden className={`pointer-events-none absolute z-10 rounded-lg border-2 border-accent bg-accent/15 ${HALF[drop]}`} />}
    <button onClick={() => actions.show(id)} aria-current={id === focus ? 'true' : undefined} aria-label={`分割の画面「${title}」`} title={title} className="flex min-w-0 items-center gap-1.5 px-1.5 pb-0.5 pt-1.5 text-left text-xs">
      <Icon className={`size-3.5 shrink-0 ${id === focus ? 'text-accent' : 'text-muted'}`} aria-hidden /><span className="min-w-0 truncate">{title}</span>
    </button>
    <span className="mt-auto flex flex-wrap items-center px-0.5 pb-0.5">
      {!full && <button onClick={() => actions.split(id, 'right')} aria-label={`分割の画面「${title}」の右に分割`} title="右に分割" className={button}><Columns2 className="size-3.5" aria-hidden /></button>}
      {!full && <button onClick={() => actions.split(id, 'bottom')} aria-label={`分割の画面「${title}」の下に分割`} title="下に分割" className={button}><Rows2 className="size-3.5" aria-hidden /></button>}
      <button onClick={() => actions.unsplit(id)} aria-label={`「${title}」を分割から外す`} title="分割から外す" className={`${button} ml-auto`}><X className="size-3.5" aria-hidden /></button>
    </span>
  </div>
}
