/** The user's spaces and their tabs (vertical, like Arc): the only place that lists what is open. */
import { useState } from 'react'
import { ArrowDown, ArrowUp, Check, Columns2, CopyPlus, KeyRound, LogOut, MoreHorizontal, PanelLeftClose, Pencil, Plus, Rows2, Search, Settings, ShieldAlert, Trash2, Undo2, X } from 'lucide-react'
import type { InboxApproval } from '../api'
import { COLORS, type Space, type State, type Tab } from '../spaces'
import { Resizer, SIDEBAR, widthVar } from '../resize'
import { below, copyOf, KIND, Menu, MenuItem, MenuLine, shortName, type Point } from './ui'

export const DOT: Record<string, string> = {
  indigo: 'bg-indigo-500', sky: 'bg-sky-500', emerald: 'bg-emerald-500', amber: 'bg-amber-500', rose: 'bg-rose-500', violet: 'bg-violet-500',
}
const COLOR_NAME: Record<string, string> = { indigo: '藍', sky: '水色', emerald: '緑', amber: '黄', rose: '赤', violet: '紫' }
export const TAB_DRAG = 'application/x-omni-tab'

export type TabActions = {
  show: (id: string) => void
  close: (id: string) => void
  closeOthers: (id: string) => void
  split: (id: string, side: 'right' | 'bottom') => void
  move: (id: string, space: string, before?: string) => void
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
  onNewTab: () => void
  /** null: nothing to take back */
  onUndo: (() => void) | null
  onApproval: (item: InboxApproval) => void
  onSpace: (id: string) => void
  onAddSpace: () => string
  onEditSpace: (id: string, patch: { name?: string; color?: string }) => void
  onRemoveSpace: (id: string) => void
  onSettings: (() => void) | null
  onPasskeys: () => void
  onSignOut: () => void
}

export default function Sidebar(props: Props) {
  const { state, wide, actions } = props
  const space = state.spaces.find((item) => item.id === state.current)!
  const [spaceMenu, setSpaceMenu] = useState<Point | null>(null)
  const [appMenu, setAppMenu] = useState<Point | null>(null)
  const [naming, setNaming] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [dropDot, setDropDot] = useState<string | null>(null)
  // A space for one project needs its name only once; mixed ones show it on every tab
  const mixed = new Set(space.tabs.map((tab) => tab.project).filter(Boolean)).size > 1
  const hidden = wide ? props.collapsed : !props.open

  const rename = (item: Space) => { setSpaceMenu(null); setName(item.name); setNaming(item.id) }
  const named = () => {
    if (naming && name.trim()) props.onEditSpace(naming, { name: name.trim().slice(0, 60) })
    setNaming(null)
  }

  return <>
    {!wide && props.open && <div className="fixed inset-0 z-30 bg-black/40" onClick={props.onClose} aria-hidden />}
    <aside aria-label="スペースとタブ" inert={hidden} style={widthVar('sidebar', props.width)}
      className={wide ? `relative flex w-[var(--sidebar-w)] shrink-0 flex-col border-r border-border bg-surface ${props.collapsed ? 'hidden' : ''}`
        : `fixed inset-y-0 left-0 z-40 flex w-[19rem] max-w-[85vw] flex-col border-r border-border bg-surface pt-[env(safe-area-inset-top)] transition-transform ${props.open ? '' : '-translate-x-full'}`}>
      <div className="flex items-center gap-1.5 p-2.5 pb-1.5">
        <button onClick={props.onSearch} aria-label="検索・移動" className="flex min-w-0 flex-1 items-center gap-2 rounded-lg border border-border bg-bg px-2.5 py-2 text-left text-sm text-muted hover:text-fg">
          <Search className="size-4 shrink-0" aria-hidden /><span className="flex-1 truncate">検索・移動</span><kbd className="hidden font-sans text-xs md:inline">Ctrl K</kbd>
        </button>
        <button onClick={wide ? props.onCollapse : props.onClose} aria-label={wide ? 'サイドバーを隠す' : 'サイドバーを閉じる'} title={wide ? 'サイドバーを隠す' : undefined}
          className="shrink-0 rounded-lg p-2 text-muted hover:text-fg">{wide ? <PanelLeftClose className="size-4" aria-hidden /> : <X className="size-4" aria-hidden />}</button>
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
        <button onClick={(event) => setSpaceMenu(below(event.currentTarget))} aria-label="スペースの操作" className="shrink-0 rounded p-1 text-muted hover:text-fg"><MoreHorizontal className="size-4" aria-hidden /></button>
      </div>

      <nav aria-label="タブ" className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        <ul onDragOver={(event) => { if (event.dataTransfer.types.includes(TAB_DRAG)) event.preventDefault() }}
          onDrop={(event) => { const id = event.dataTransfer.getData(TAB_DRAG); if (id) { event.preventDefault(); actions.move(id, space.id) } }}>
          {space.tabs.map((tab, index) => <TabRow key={tab.id} {...props} tab={tab} next={space.tabs[index + 1]?.id} above={space.tabs[index - 1]?.id}
            afterNext={space.tabs[index + 2]?.id} mixed={mixed} space={space} />)}
        </ul>
        <button onClick={props.onNewTab} title="新しいタブ（Alt+N）" className="mt-1 flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm text-muted hover:bg-raised/60 hover:text-fg">
          <Plus className="size-4 shrink-0" aria-hidden />新しいタブ</button>
      </nav>

      <div className="flex items-center gap-1 border-t border-border px-2 py-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
        <div role="group" aria-label="スペース" className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto">
          {state.spaces.map((item) => <button key={item.id} onClick={() => props.onSpace(item.id)} aria-label={`スペース: ${item.name}`} title={item.name} aria-pressed={item.id === space.id}
            onDragOver={(event) => { if (event.dataTransfer.types.includes(TAB_DRAG)) { event.preventDefault(); setDropDot(item.id) } }}
            onDragLeave={() => setDropDot(null)}
            onDrop={(event) => { setDropDot(null); const id = event.dataTransfer.getData(TAB_DRAG); if (id) { event.preventDefault(); actions.move(id, item.id) } }}
            className={`flex size-8 shrink-0 items-center justify-center rounded-lg ${dropDot === item.id ? 'bg-accent/25' : item.id === space.id ? 'bg-raised' : 'hover:bg-raised/60'}`}>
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

    {spaceMenu && <Menu at={spaceMenu} label="スペースの操作" onClose={() => setSpaceMenu(null)}>
      <MenuItem icon={Pencil} label="名前を変更" onClick={() => rename(space)} />
      <div role="group" aria-label="色" className="flex gap-1 px-2 py-1.5">
        {COLORS.map((color) => <button key={color} aria-label={`色: ${COLOR_NAME[color]}`} aria-pressed={space.color === color} onClick={() => { setSpaceMenu(null); props.onEditSpace(space.id, { color }) }}
          className="flex size-8 items-center justify-center rounded-lg hover:bg-raised"><span className={`flex size-5 items-center justify-center rounded-full ${DOT[color]}`}>{space.color === color && <Check className="size-3.5 text-white" aria-hidden />}</span></button>)}
      </div>
      <MenuLine />
      <MenuItem icon={Trash2} label="スペースを削除" danger disabled={state.spaces.length < 2} onClick={() => {
        setSpaceMenu(null)
        if (window.confirm(`スペース「${space.name}」と、そのタブ ${space.tabs.length} 個を閉じますか？会話やファイルは消えません。`)) props.onRemoveSpace(space.id)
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

function TabRow({ tab, above, next, afterNext, mixed, space, state, shown, focus, titles, busy, unsaved, actions, wide }: Props & {
  tab: Tab; above?: string; next?: string; afterNext?: string; mixed: boolean; space: Space
}) {
  const [menu, setMenu] = useState<Point | null>(null)
  const [drop, setDrop] = useState<'before' | 'after' | null>(null)
  const [name, setName] = useState<string | null>(null)
  const { icon: Icon } = KIND[tab.kind]
  const title = titles(tab)
  const working = busy(tab)
  const visible = shown.includes(tab.id)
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
      actions.move(id, space.id, side === 'before' ? tab.id : next === id ? afterNext : next)
    }}
    onContextMenu={(event) => { event.preventDefault(); setMenu({ x: event.clientX, y: event.clientY }) }}
    className={`group relative mb-0.5 flex items-center rounded-lg ${tab.id === focus ? 'bg-bg shadow-sm ring-1 ring-border' : visible ? 'bg-raised' : 'hover:bg-raised/60'}`}>
    {drop && <span aria-hidden className={`absolute inset-x-1 h-0.5 rounded bg-accent ${drop === 'before' ? '-top-0.5' : '-bottom-0.5'}`} />}
    <button onClick={() => actions.show(tab.id)} onDoubleClick={() => { if (wide) rename() }} onAuxClick={(event) => { if (event.button === 1) actions.close(tab.id) }} aria-current={tab.id === focus ? 'page' : undefined}
      title={tab.project ? `${title}（${tab.project}）` : title} className="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm">
      <Icon className={`size-4 shrink-0 ${tab.id === focus ? 'text-accent' : 'text-muted'}`} aria-hidden />
      <span className="min-w-0 flex-1"><span className="block truncate">{title}</span>
        {project && <span className="block truncate text-xs text-muted">{project}</span>}</span>
      {working && <span className={`size-2 shrink-0 animate-pulse rounded-full ${working === 'waiting' ? 'bg-warn' : 'bg-accent'}`} aria-label={working === 'waiting' ? '判断待ち' : '実行中'} />}
      {unsaved.has(tab.id) && <span className="shrink-0 text-xs text-warn" aria-label="未保存">●</span>}
    </button>
    <button onClick={(event) => setMenu(below(event.currentTarget))} aria-label={`タブ「${title}」の操作`}
      className={`shrink-0 rounded p-1 text-muted hover:text-fg focus-visible:block ${wide && !menu ? 'hidden group-hover:block' : ''}`}><MoreHorizontal className="size-4" aria-hidden /></button>
    <button onClick={() => actions.close(tab.id)} aria-label={`タブ「${title}」を閉じる`} title="閉じる（Alt+W）"
      className={`mr-1 shrink-0 rounded p-1 text-muted hover:text-fg focus-visible:block ${wide ? 'hidden group-hover:block' : ''}`}><X className="size-4" aria-hidden /></button>
    {menu && <Menu at={menu} label={`タブ「${title}」の操作`} onClose={() => setMenu(null)}>
      {wide && <MenuItem icon={Columns2} label="右に並べる" onClick={run(() => actions.split(tab.id, 'right'))} />}
      {wide && <MenuItem icon={Rows2} label="下に並べる" onClick={run(() => actions.split(tab.id, 'bottom'))} />}
      <MenuItem icon={Pencil} label="名前を変更" onClick={run(rename)} />
      <MenuItem icon={CopyPlus} label="新しいタブに複製" onClick={run(() => actions.duplicate(tab.id))} />
      <MenuItem icon={ArrowUp} label="上へ移動" disabled={!above} onClick={run(() => actions.move(tab.id, space.id, above))} />
      <MenuItem icon={ArrowDown} label="下へ移動" disabled={!next} onClick={run(() => actions.move(tab.id, space.id, afterNext))} />
      {state.spaces.length > 1 && <MenuLine />}
      {state.spaces.filter((item) => item.id !== space.id).map((item) => <MenuItem key={item.id} label={`「${item.name}」へ移す`} onClick={run(() => actions.move(tab.id, item.id))}
        icon={() => <span className={`mx-0.5 size-3 shrink-0 rounded-full ${DOT[item.color] ?? DOT.indigo}`} />} />)}
      <MenuLine />
      <MenuItem icon={X} label="閉じる" hint="Alt W" onClick={run(() => actions.close(tab.id))} />
      <MenuItem label="ほかのタブを閉じる" disabled={space.tabs.length < 2} onClick={run(() => actions.closeOthers(tab.id))} />
    </Menu>}
  </li>
}
