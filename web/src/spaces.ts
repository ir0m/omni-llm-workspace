/**
 * Spaces, tabs and split panes, as plain data and pure functions (no React, no browser).
 *
 * A space is a named list of tabs; a tab shows one place (a chat, a file, a graph…) of any project.
 * Tabs can be in a folder of their space. The list is always in the order it is shown: folder by folder, then the rest.
 * A layout says which tabs of a space are on the screen: one tab, or a tree of splits.
 * `normalize` keeps every state usable: at least one space, one tab in each, and no pane without its tab.
 */
export type TabKind = 'start' | 'chat' | 'graph' | 'mission' | 'file' | 'git' | 'terminal' | 'commands'
/** Where a tab is. `ref` is the conversation, the file path or the graph run. */
export type Place = { kind: TabKind; project: string | null; ref: string | null }
/** `name` is the one the user gave the tab; without it the tab is named after what it shows. */
export type Tab = Place & { id: string; name?: string; folder?: string }
export type Folder = { id: string; name: string }
export type Space = { id: string; name: string; color: string; tabs: Tab[]; folders?: Folder[] }
export type Split = { dir: 'row' | 'col'; ratio: number; a: Node; b: Node }
export type Node = string | Split
export type Layout = { root: Node; focus: string }
export type State = { spaces: Space[]; current: string; layouts: Record<string, Layout> }
export type Side = 'left' | 'right' | 'top' | 'bottom' | 'center'
export type Rect = { x: number; y: number; w: number; h: number }

export const MAX_PANES = 4
export const COLORS = ['indigo', 'sky', 'emerald', 'amber', 'rose', 'violet'] as const
const KINDS: TabKind[] = ['start', 'chat', 'graph', 'mission', 'file', 'git', 'terminal', 'commands']

export const START: Place = { kind: 'start', project: null, ref: null }

export function newId(): string {
  // randomUUID is missing on plain HTTP pages
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`
}

/** Always with the same order of fields: spaces are compared by their JSON. */
const tabAt = (id: string, place: Place, name?: string, folder?: string): Tab =>
  ({ id, kind: place.kind, project: place.project, ref: place.ref, ...(name ? { name } : {}), ...(folder ? { folder } : {}) })
export const makeTab = (place: Place, folder?: string): Tab => tabAt(newId(), place, undefined, folder)
export const makeSpace = (name: string, color: string = COLORS[0], tabs: Tab[] = [makeTab(START)]): Space => ({ id: newId(), name, color, tabs })

export const samePlace = (a: Place, b: Place) => a.kind === b.kind && a.project === b.project && a.ref === b.ref

// --- Addresses ---------------------------------------------------------------------------------------------------

export function toHash({ kind, project, ref }: Place): string {
  if (kind === 'mission') return ref ? `#/mission/${encodeURIComponent(ref)}` : '#/mission'
  if (kind === 'chat' && ref) return `#/c/${ref}`
  if (project === null) return kind === 'chat' ? '#/chat' : '#/'
  const base = `#/p/${encodeURIComponent(project)}`
  if (kind === 'start') return base
  return `${base}/${kind}${ref ? `/${encodeURIComponent(ref)}` : ''}`
}

/** The place an address names, or null when it isn't one of ours. A chat's project is not in its address. */
export function fromHash(hash: string): Place | null {
  if (['', '#', '#/', '#/ai', '#/docs'].includes(hash)) return START
  if (hash === '#/chat') return { kind: 'chat', project: null, ref: null }
  if (hash === '#/mission') return { kind: 'mission', project: null, ref: null }
  const mission = hash.match(/^#\/mission\/([^/]+)$/)
  if (mission) {
    try { return { kind: 'mission', project: null, ref: decodeURIComponent(mission[1]) } } catch { return null }
  }
  const chat = hash.match(/^#\/c\/([\w-]+)$/)
  if (chat) return { kind: 'chat', project: null, ref: chat[1] }
  const match = hash.match(/^#\/p\/([^/]+)(?:\/([a-z]+)(?:\/([^/]+))?)?$/)
  if (!match) return null
  const kind = (match[2] ?? 'start') as TabKind
  if (!KINDS.includes(kind)) return null
  try {
    return { kind, project: decodeURIComponent(match[1]), ref: match[3] ? decodeURIComponent(match[3]) : null }
  } catch {
    return null
  }
}

/** Whether a tab already shows what is asked for, so it is shown instead of opening a second one. */
export function shows(tab: Tab, place: Place): boolean {
  if (tab.kind !== place.kind) return false
  if (place.kind === 'mission') return true
  if (place.kind === 'chat') return place.ref !== null && tab.ref === place.ref
  if (place.kind === 'start') return false
  if (tab.project !== place.project) return false
  if (place.kind === 'graph') return true  // one graph tab per project; it moves to the run asked for
  return tab.ref === place.ref
}

// --- Split tree --------------------------------------------------------------------------------------------------

export const leaves = (node: Node): string[] => typeof node === 'string' ? [node] : [...leaves(node.a), ...leaves(node.b)]

function without(node: Node, tab: string): Node | null {
  if (typeof node === 'string') return node === tab ? null : node
  const a = without(node.a, tab)
  const b = without(node.b, tab)
  if (a === null) return b
  if (b === null) return a
  return a === node.a && b === node.b ? node : { ...node, a, b }
}

function swap(node: Node, from: string, to: Node): Node {
  if (typeof node === 'string') return node === from ? to : node
  return { ...node, a: swap(node.a, from, to), b: swap(node.b, from, to) }
}

export function setRatio(node: Node, path: string, ratio: number): Node {
  if (typeof node === 'string') return node
  if (path === '') return { ...node, ratio: Math.min(0.85, Math.max(0.15, ratio)) }
  return path[0] === 'a' ? { ...node, a: setRatio(node.a, path.slice(1), ratio) } : { ...node, b: setRatio(node.b, path.slice(1), ratio) }
}

/** Where each pane and each divider is, as fractions of the whole area. */
export function measure(node: Node, area: Rect = { x: 0, y: 0, w: 1, h: 1 }, path = ''): {
  panes: { tab: string; rect: Rect }[]
  dividers: { path: string; dir: 'row' | 'col'; at: Rect; ratio: number }[]
} {
  if (typeof node === 'string') return { panes: [{ tab: node, rect: area }], dividers: [] }
  const { x, y, w, h } = area
  const row = node.dir === 'row'
  const first = measure(node.a, row ? { x, y, w: w * node.ratio, h } : { x, y, w, h: h * node.ratio }, `${path}a`)
  const second = measure(node.b, row ? { x: x + w * node.ratio, y, w: w * (1 - node.ratio), h }
    : { x, y: y + h * node.ratio, w, h: h * (1 - node.ratio) }, `${path}b`)
  return { panes: [...first.panes, ...second.panes], dividers: [{ path, dir: node.dir, at: area, ratio: node.ratio }, ...first.dividers, ...second.dividers] }
}

// --- State -------------------------------------------------------------------------------------------------------

export function initial(): State {
  const space = makeSpace('マイスペース')
  return normalize({ spaces: [space], current: space.id, layouts: {} })
}

/** The tabs in the order they are shown, and none in a folder that is gone. */
function arrange(space: Space): Space {
  const { folders = [], ...rest } = space
  if (!folders.length && !space.folders && !space.tabs.some((tab) => tab.folder)) return space
  const known = new Set(folders.map((folder) => folder.id))
  const tabs = space.tabs.map((tab) => tab.folder && !known.has(tab.folder) ? tabAt(tab.id, tab, tab.name) : tab)
  return { ...rest, tabs: [...folders.flatMap((folder) => tabs.filter((tab) => tab.folder === folder.id)), ...tabs.filter((tab) => !tab.folder)],
    ...(folders.length ? { folders } : {}) }
}

export function normalize(state: State): State {
  const spaces = (state.spaces.length ? state.spaces : [makeSpace('マイスペース')])
    .map((space) => arrange(space.tabs.length ? space : { ...space, tabs: [makeTab(START)] }))
  const layouts: Record<string, Layout> = {}
  for (const space of spaces) {
    const known = new Set(space.tabs.map((tab) => tab.id))
    const old = state.layouts[space.id]
    let root: Node | null = old?.root ?? null
    const seen = new Set<string>()
    for (const tab of old ? leaves(old.root) : []) {
      if (root !== null && (!known.has(tab) || seen.has(tab))) root = without(root, tab)
      seen.add(tab)
    }
    root ??= space.tabs[0].id
    const shown = leaves(root)
    layouts[space.id] = { root, focus: old && shown.includes(old.focus) ? old.focus : shown[0] }
  }
  return { spaces, current: spaces.some((space) => space.id === state.current) ? state.current : spaces[0].id, layouts }
}

export const spaceOf = (state: State) => state.spaces.find((space) => space.id === state.current)!
export const layoutOf = (state: State) => state.layouts[state.current]
export const findTab = (state: State, id: string) => {
  for (const space of state.spaces) {
    const tab = space.tabs.find((item) => item.id === id)
    if (tab) return { space, tab }
  }
  return null
}
export const focused = (state: State): Tab => findTab(state, layoutOf(state).focus)!.tab

const withSpace = (state: State, id: string, change: (space: Space) => Space): State =>
  ({ ...state, spaces: state.spaces.map((space) => space.id === id ? arrange(change(space)) : space) })
const withLayout = (state: State, id: string, layout: Layout): State => ({ ...state, layouts: { ...state.layouts, [id]: layout } })

/** Show a tab: its pane if it is already on the screen, else in place of the tab in `pane` (the focused one). */
export function show(state: State, id: string, pane?: string): State {
  const found = findTab(state, id)
  if (!found) return state
  const layout = state.layouts[found.space.id]
  const target = pane && leaves(layout.root).includes(pane) ? pane : layout.focus
  const root = leaves(layout.root).includes(id) ? layout.root : swap(layout.root, target, id)
  return withLayout({ ...state, current: found.space.id }, found.space.id, { root, focus: id })
}

/** Move a tab to another place, like following a link in it. A given name stays while it is the same kind of place. */
export const go = (state: State, id: string, place: Place): State => {
  const found = findTab(state, id)
  return found ? withSpace(state, found.space.id, (space) => ({ ...space,
    tabs: space.tabs.map((tab) => tab.id === id
      ? tabAt(id, place, tab.kind === place.kind && tab.project === place.project ? tab.name : undefined, tab.folder) : tab) })) : state
}

/** Name a tab; an empty name gives it back its automatic one. */
export const nameTab = (state: State, id: string, name: string): State => {
  const found = findTab(state, id)
  const given = name.trim().slice(0, 60)
  return found ? withSpace(state, found.space.id, (space) => ({ ...space, tabs: space.tabs.map((tab) => tab.id === id ? tabAt(id, tab, given, tab.folder) : tab) })) : state
}

/** Add a tab after another one, in the same folder; an empty search page belongs to no folder. */
function add(state: State, tab: Tab, after?: string): State {
  return withSpace(state, state.current, (space) => {
    const index = after ? space.tabs.findIndex((item) => item.id === after) : -1
    const tabs = [...space.tabs]
    tabs.splice(index < 0 ? tabs.length : index + 1, 0, tab.kind === 'start' ? tab : tabAt(tab.id, tab, tab.name, space.tabs[index]?.folder))
    return { ...space, tabs }
  })
}

/**
 * Open a place.
 * - "here": in the focused tab
 * - "tab": in a new tab, shown in the focused pane
 * - "beside": next to `from`, so what the user was reading stays (needs a wide screen; `split` is false on phones)
 * A tab that already shows the place is used instead of a second one.
 */
export function open(state: State, place: Place, how: 'here' | 'tab' | 'beside' = 'here', from?: string, split = true): State {
  const here = spaceOf(state)
  const existing = here.tabs.find((tab) => shows(tab, place))
    ?? state.spaces.flatMap((space) => space.tabs).find((tab) => shows(tab, place))
  const origin = from && leaves(layoutOf(state).root).includes(from) ? from : layoutOf(state).focus
  let next = state
  let id: string
  if (existing) {
    id = existing.id
    if (place.ref !== null || place.kind !== 'graph') next = go(next, id, { ...place, project: place.project ?? existing.project })
    const away = !here.tabs.includes(existing)
    if (how === 'here') {
      // The search page the user came from has done its job
      const before = findTab(state, origin)!.tab
      next = show(next, id, origin)
      return before.kind === 'start' && before.id !== id && !away ? close(next, origin) : next
    }
    if (away) return show(next, id)
  } else if (how === 'here') {
    return show(go(next, origin, place), origin)
  } else {
    const tab = makeTab(place)
    id = tab.id
    next = add(next, tab, origin)
  }
  const shown = leaves(layoutOf(next).root)
  if (how === 'tab' || !split || shown.includes(id)) return show(next, id)
  const other = shown.filter((tab) => tab !== origin).at(-1)
  return other ? show(next, id, other) : dock(next, id, origin, 'right')
}

/** Put a tab of this space at one side of a pane (or in it, for "center"). */
export function dock(state: State, id: string, pane: string, side: Side): State {
  const layout = layoutOf(state)
  if (!spaceOf(state).tabs.some((tab) => tab.id === id) || !leaves(layout.root).includes(pane)) return state
  if (id === pane) return withLayout(state, state.current, { ...layout, focus: id })
  const shown = leaves(layout.root)
  if (side === 'center') {
    // Both on the screen: they change places
    const root = shown.includes(id) ? swap(swap(swap(layout.root, pane, '\0'), id, pane), '\0', id) : swap(layout.root, pane, id)
    return withLayout(state, state.current, { root, focus: id })
  }
  if (!shown.includes(id) && shown.length >= MAX_PANES) return show(state, id, pane)
  const base = without(layout.root, id)!
  const row = side === 'left' || side === 'right'
  const first = side === 'left' || side === 'top'
  const root = swap(base, pane, { dir: row ? 'row' : 'col', ratio: 0.5, a: first ? id : pane, b: first ? pane : id })
  return withLayout(state, state.current, { root, focus: id })
}

/** Split a pane with a new search page in the new half. */
export function splitWith(state: State, pane: string, side: 'right' | 'bottom', place: Place = START): State {
  if (leaves(layoutOf(state).root).length >= MAX_PANES) return state
  const tab = makeTab(place)
  return dock(add(state, tab, pane), tab.id, pane, side)
}

/** Take a pane off the screen; its tab stays in the space. */
export function unsplit(state: State, id: string): State {
  const layout = layoutOf(state)
  const root = without(layout.root, id)
  if (root === null) return state
  return withLayout(state, state.current, { root, focus: layout.focus === id ? leaves(root)[0] : layout.focus })
}

/** Only the focused pane stays on the screen. */
export const unsplitAll = (state: State): State => {
  const { root, focus } = layoutOf(state)
  return typeof root === 'string' ? state : withLayout(state, state.current, { root: focus, focus })
}

export function close(state: State, id: string): State {
  const found = findTab(state, id)
  if (!found) return state
  const { space } = found
  const layout = state.layouts[space.id]
  const index = space.tabs.findIndex((tab) => tab.id === id)
  const tabs = space.tabs.filter((tab) => tab.id !== id)
  let next = withSpace(state, space.id, (item) => ({ ...item, tabs }))
  if (leaves(layout.root).length === 1 && layout.root === id) {
    const neighbour = tabs[Math.min(index, tabs.length - 1)]
    if (neighbour) next = withLayout(next, space.id, { root: neighbour.id, focus: neighbour.id })
  }
  return normalize(next)
}

const insert = <T extends { id: string }>(items: T[], item: T, before?: string): T[] => {
  const rest = items.filter((other) => other.id !== item.id)
  const index = before ? rest.findIndex((other) => other.id === before) : -1
  rest.splice(index < 0 ? rest.length : index, 0, item)
  return rest
}

/** Put a tab before another one (or last) in a folder, or outside of the folders, of a space. */
export function moveTab(state: State, id: string, spaceId: string, before?: string, folder: string | null = null): State {
  const found = findTab(state, id)
  if (!found || id === before || !state.spaces.some((space) => space.id === spaceId)) return state
  const taken = withSpace(state, found.space.id, (space) => ({ ...space, tabs: space.tabs.filter((tab) => tab.id !== id) }))
  const tab = tabAt(id, found.tab, found.tab.name, folder ?? undefined)
  return normalize(withSpace(taken, spaceId, (space) => ({ ...space, tabs: insert(space.tabs, tab, before) })))
}

// --- Folders of the current space --------------------------------------------------------------------------------

const withFolders = (state: State, change: (folders: Folder[]) => Folder[]): State =>
  withSpace(state, state.current, (space) => ({ ...space, folders: change(space.folders ?? []) }))

/** A new folder, with a tab in it when one is given. */
export function addFolder(state: State, name: string, tab?: string): State {
  const folder = { id: newId(), name }
  const next = withFolders(state, (folders) => [...folders, folder])
  return tab ? moveTab(next, tab, state.current, undefined, folder.id) : next
}
export const nameFolder = (state: State, id: string, name: string): State =>
  withFolders(state, (folders) => folders.map((folder) => folder.id === id ? { id, name: name.trim().slice(0, 60) || folder.name } : folder))
/** Take a folder away; its tabs stay. */
export const removeFolder = (state: State, id: string): State => withFolders(state, (folders) => folders.filter((folder) => folder.id !== id))
export const closeFolder = (state: State, id: string): State =>
  spaceOf(state).tabs.filter((tab) => tab.folder === id).reduce((next, tab) => close(next, tab.id), removeFolder(state, id))
export const moveFolder = (state: State, id: string, before?: string): State => withFolders(state, (folders) => {
  const folder = folders.find((item) => item.id === id)
  return folder && id !== before ? insert(folders, folder, before) : folders
})

/** A second tab at the same place, next to the first and shown in its pane. */
export function duplicate(state: State, id: string): State {
  const found = findTab(state, id)
  if (!found) return state
  const tab = makeTab(found.tab, found.tab.folder)
  const next = withSpace(state, found.space.id, (space) => {
    const tabs = [...space.tabs]
    tabs.splice(tabs.findIndex((item) => item.id === id) + 1, 0, tab)
    return { ...space, tabs }
  })
  return show(next, tab.id, id)
}

const shape = (node: Node): string => typeof node === 'string' ? '.' : `(${shape(node.a)}${node.dir}${shape(node.b)})`

/** Whether both have the same spaces, folders, tabs and split; which tab a pane shows and what a tab shows don't matter. */
export function sameArrangement(a: State, b: State): boolean {
  const order = (state: State) => JSON.stringify(state.spaces.map((space) =>
    [space.id, (space.folders ?? []).map((folder) => folder.id), space.tabs.map((tab) => [tab.id, tab.folder])]))
  if (order(a) !== order(b)) return false
  return b.spaces.every((space) => {
    const [before, after] = [a.layouts[space.id].root, b.layouts[space.id].root]
    if (shape(before) !== shape(after)) return false
    const [was, now] = [leaves(before), leaves(after)]
    return was.join() === now.join() || [...was].sort().join() !== [...now].sort().join()  // the same tabs changed places
  })
}

/**
 * Take back the step from `before` to `after`. What tabs show by now stays, and so do spaces and tabs that came
 * from another device since.
 */
export function undo(current: State, before: State, after: State): State {
  const now = new Map(current.spaces.flatMap((space) => space.tabs.map((tab) => [tab.id, tab] as const)))
  const known = new Set([...before.spaces, ...after.spaces].flatMap((space) =>
    [space.id, ...space.tabs.map((tab) => tab.id), ...(space.folders ?? []).map((folder) => folder.id)]))
  const named = new Map(current.spaces.map((space) => [space.id, space]))
  const spaces: Space[] = before.spaces.map((space) => ({ ...space, name: named.get(space.id)?.name ?? space.name, color: named.get(space.id)?.color ?? space.color,
    folders: [...(space.folders ?? []).map((folder) => named.get(space.id)?.folders?.find((item) => item.id === folder.id) ?? folder),
      ...(named.get(space.id)?.folders ?? []).filter((folder) => !known.has(folder.id))],
    tabs: space.tabs.map((tab) => { const shown = now.get(tab.id) ?? tab; return tabAt(tab.id, shown, shown.name, tab.folder) }) }))
  for (const space of current.spaces) {
    const fresh = space.tabs.filter((tab) => !known.has(tab.id))
    const target = spaces.find((item) => item.id === space.id)
    if (target) target.tabs = [...target.tabs, ...fresh]
    else if (!known.has(space.id)) spaces.push({ ...space, tabs: fresh })
    else if (fresh.length) spaces[0].tabs = [...spaces[0].tabs, ...fresh]
  }
  return normalize({ spaces, current: before.current, layouts: { ...current.layouts, ...before.layouts } })
}

export const switchTo = (state: State, id: string): State => normalize({ ...state, current: id })
export const addSpace = (state: State, name: string, color: string): State => {
  const space = makeSpace(name, color)
  return normalize({ ...state, spaces: [...state.spaces, space], current: space.id })
}
export const editSpace = (state: State, id: string, patch: { name?: string; color?: string }): State =>
  withSpace(state, id, (space) => ({ ...space, ...patch }))
/** Put a space before another one, or last. */
export const moveSpace = (state: State, id: string, before?: string): State => {
  const space = state.spaces.find((item) => item.id === id)
  return space && id !== before ? { ...state, spaces: insert(state.spaces, space, before) } : state
}
export const removeSpace = (state: State, id: string): State => {
  const index = state.spaces.findIndex((space) => space.id === id)
  if (index < 0) return state
  const spaces = state.spaces.filter((space) => space.id !== id)
  const current = state.current === id ? spaces[Math.min(index, spaces.length - 1)]?.id ?? '' : state.current
  return normalize({ ...state, spaces, current })
}

/** `theirs`, in the order the items were given here since `base`; as it is when nothing was reordered here. */
function reordered<T extends { id: string }>(base: T[], mine: T[], theirs: T[]): T[] {
  const common = (items: T[], others: T[]) => items.filter((item) => others.some((other) => other.id === item.id)).map((item) => item.id)
  if (common(base, mine).join() === common(mine, base).join()) return theirs
  const order = common(mine, theirs)
  let at = 0
  return theirs.map((item) => {
    if (!order.includes(item.id)) return item
    const id = order[at++]
    return theirs.find((other) => other.id === id)!
  })
}

/**
 * Another device changed the spaces while this one did too: take the other's spaces and repeat on them what was
 * done here since `base`, the version both started from.
 */
export function merge(base: Space[], mine: Space[], theirs: Space[]): Space[] {
  const tabsOf = (spaces: Space[]) => new Map(spaces.flatMap((space) => space.tabs.map((tab) => [tab.id, { tab, space: space.id }] as const)))
  const [was, now, there] = [tabsOf(base), tabsOf(mine), tabsOf(theirs)]
  const before = new Map(base.map((space) => [space.id, space]))
  const local = new Map(mine.map((space) => [space.id, space]))
  const taken = theirs.filter((space) => local.has(space.id) || !before.has(space.id))
  const has = (id: string) => taken.some((space) => space.id === id)
  /** The space a tab of theirs belongs in: where it was moved to here, else where they have it */
  const home = (id: string, space: string) => {
    const moved = now.get(id)?.space
    return moved && was.has(id) && was.get(id)!.space !== moved && was.get(id)!.space === space && has(moved) ? moved : space
  }
  const result: Space[] = taken.map((space) => {
    const old = before.get(space.id)
    const own = local.get(space.id)
    const tabs = theirs.flatMap((from) => from.tabs.filter((tab) => home(tab.id, from.id) === space.id && (from.id === space.id || now.has(tab.id))))
      .filter((tab) => now.has(tab.id) || !was.has(tab.id)).map((tab) => {
        const changed = now.get(tab.id)?.tab
        const original = was.get(tab.id)?.tab
        if (!changed) return tab
        const place = original && samePlace(changed, original) && changed.name === original.name ? tab : changed
        const folder = original && changed.folder === original.folder ? tab.folder : changed.folder
        return tabAt(tab.id, place, place.name, folder)
      })
    const folders = (space.folders ?? []).filter((folder) => own?.folders?.some((item) => item.id === folder.id) || !old?.folders?.some((item) => item.id === folder.id))
      .map((folder) => {
        const [mineName, oldName] = [own?.folders, old?.folders].map((items) => items?.find((item) => item.id === folder.id)?.name)
        return mineName && mineName !== oldName ? { id: folder.id, name: mineName } : folder
      })
    const added = (own?.folders ?? []).filter((folder) => ![...(old?.folders ?? []), ...folders].some((item) => item.id === folder.id))
    return { id: space.id, name: own && old && own.name !== old.name ? own.name : space.name,
      color: own && old && own.color !== old.color ? own.color : space.color,
      tabs: reordered(old?.tabs ?? [], own?.tabs ?? [], tabs), folders: reordered([...(old?.folders ?? []), ...added], own?.folders ?? [], [...folders, ...added]) }
  })
  for (const space of mine) {
    const kept = space.tabs.filter((tab) => !was.has(tab.id) && !there.has(tab.id))
    const target = result.find((item) => item.id === space.id)
    if (target) {
      // Tabs that are new in this space go after the tab they are below here
      const old = before.get(space.id)?.tabs
      space.tabs.forEach((tab, index) => {
        if (old?.some((item) => item.id === tab.id)) return
        const own = target.tabs.find((item) => item.id === tab.id) ?? (kept.includes(tab) ? tab : null)
        if (!own) return
        const rest = target.tabs.filter((item) => item !== own)
        const above = index ? rest.findIndex((item) => item.id === space.tabs[index - 1].id) : -1
        target.tabs = index && above < 0 ? [...rest, own] : [...rest.slice(0, above + 1), own, ...rest.slice(above + 1)]
      })
    } else if (!before.has(space.id)) result.push({ ...space, tabs: kept, folders: space.folders ?? [] })
    else if (kept.length && result.length) result[0] = { ...result[0], tabs: [...result[0].tabs, ...kept] }
  }
  return reordered([...base, ...mine.filter((space) => !before.has(space.id))], mine, result).map(arrange)
}

/** Saved data can be old or damaged; anything unusable is dropped. */
export function readSpaces(value: unknown): Space[] {
  if (!Array.isArray(value)) return []
  const seen = new Set<string>()
  const fresh = (id: unknown): id is string => typeof id === 'string' && !!id && !seen.has(id) && !!seen.add(id)
  const text = (item: unknown) => typeof item === 'string' ? item : null
  return value.flatMap((space) => {
    if (!space || !fresh(space.id) || typeof space.name !== 'string' || !Array.isArray(space.tabs)) return []
    const folders: Folder[] = (Array.isArray(space.folders) ? space.folders : []).flatMap((folder: Folder) =>
      folder && fresh(folder.id) && text(folder.name) ? [{ id: folder.id, name: folder.name }] : [])
    const tabs: Tab[] = space.tabs.flatMap((tab: Tab) => tab && fresh(tab.id) && KINDS.includes(tab.kind)
      ? [tabAt(tab.id, { kind: tab.kind, project: text(tab.project), ref: text(tab.ref) }, text(tab.name) ?? undefined, text(tab.folder) ?? undefined)] : [])
    return [arrange({ id: space.id, name: space.name, color: text(space.color) ?? COLORS[0], tabs, folders })]
  })
}
