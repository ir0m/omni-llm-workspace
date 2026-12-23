/**
 * The search page: the root of everything. It lists the projects, then what one project has (chat, graph, files…),
 * and searches all of it, like a browser's address bar. A new tab shows it as a page, ⌘K as an overlay.
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, ChevronDown, ChevronRight, Copy, Download, Eye, File, Folder, FolderPlus, MessageSquare, MessageSquarePlus, RefreshCw, Search, Settings, X } from 'lucide-react'
import { api, type Conversation, type Project } from '../api'
import type { How, Shell } from '../shell'
import { START, type Place, type Tab } from '../spaces'
import ChatList, { chatPlace } from './ChatList'
import { ProjectDialog } from './ProjectPicker'
import { copyOf, KIND, projectKinds, shortName } from './ui'

type Hit = { key: string; group: string; label: string; detail?: string; icon: React.ReactNode; run: (how: How) => void }

const icon = 'size-4 shrink-0 text-muted'
const words = (query: string) => query.toLowerCase().split(/\s+/).filter(Boolean)
const matches = (text: string, query: string[]) => { const low = text.toLowerCase(); return query.every((word) => low.includes(word)) }

export default function Finder({ shell, project, onOpen, overlay, autoFocus = false }: {
  shell: Shell
  project: string | null
  onOpen: (place: Place, how: How) => void
  autoFocus?: boolean
  /** ⌘K: also finds the open tabs, and closes */
  overlay?: { tabs: { tab: Tab; title: string; space: string }[]; onShow: (id: string) => void; onClose: () => void }
}) {
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const [files, setFiles] = useState<string[]>([])
  const [dialog, setDialog] = useState<'create' | 'clone' | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => {
    // A new space opens with this page while its name is being typed in the sidebar
    if (autoFocus && !document.activeElement?.matches('aside input')) input.current?.focus()
  }, [autoFocus])
  const search = words(query)
  const searching = search.length > 0
  const kinds = projectKinds(shell.config?.capabilities)

  useEffect(() => {
    setFiles([])
    if (!project || !query.trim()) return
    let current = true
    const timer = window.setTimeout(() => {
      api.searchProject(project, query.trim(), 'name').then((found) => { if (current) setFiles(found.files.slice(0, 12)) }).catch(() => { /* the other results still help */ })
    }, 200)
    return () => { current = false; window.clearTimeout(timer) }
  }, [project, query])

  const projects = useMemo(() => {
    const used = new Map<string, number>()
    for (const item of shell.conversations) if (item.project) used.set(item.project, Math.max(used.get(item.project) ?? 0, item.updated_at))
    return [...shell.projects?.projects ?? []].sort((a, b) => (used.get(b.name) ?? 0) - (used.get(a.name) ?? 0) || a.name.localeCompare(b.name))
  }, [shell.projects, shell.conversations])

  const hits = useMemo<Hit[]>(() => {
    if (!searching && !overlay) return []
    const out: Hit[] = []
    const found = (text: string) => !searching || matches(text, search)
    for (const { tab, title, space } of overlay?.tabs ?? []) {
      const Icon = KIND[tab.kind].icon
      if (found(`${title} ${tab.project ?? ''}`)) out.push({ key: `t:${tab.id}`, group: '開いているタブ', label: title,
        detail: [tab.project && shortName(tab.project), space].filter(Boolean).join(' · '), icon: <Icon className={icon} />, run: () => overlay!.onShow(tab.id) })
    }
    if (project) for (const kind of kinds) if (found(`${KIND[kind].label} ${project}`)) {
      const Icon = KIND[kind].icon
      out.push({ key: `k:${kind}`, group: shortName(project), label: kind === 'chat' ? '新しいチャット' : KIND[kind].label, detail: KIND[kind].about, icon: <Icon className={icon} />,
        run: (how) => onOpen({ kind, project, ref: null }, how) })
    }
    for (const path of files) out.push({ key: `f:${path}`, group: 'ファイル', label: path, icon: <File className={icon} />, run: (how) => onOpen({ kind: 'file', project, ref: path }, how) })
    const some = projects.filter((item) => found(item.name)).slice(0, searching ? 12 : 8)
    for (const item of some) out.push({ key: `p:${item.name}`, group: 'プロジェクト', label: item.name, detail: item.git?.branch ?? undefined, icon: <Folder className={icon} />,
      run: (how) => onOpen({ kind: 'start', project: item.name, ref: null }, how) })
    const chats = shell.conversations.filter((item) => (searching || !item.hidden) && found(`${item.title} ${item.project ?? ''}`))
      .sort((a, b) => Number(b.project === project) - Number(a.project === project) || b.updated_at - a.updated_at).slice(0, searching ? 15 : 6)
    for (const item of chats) out.push({ key: `c:${item.id}`, group: 'チャット', label: item.title || '無題', detail: item.project ? shortName(item.project) : undefined,
      icon: <MessageSquare className={icon} />, run: (how) => onOpen(chatPlace(item), how) })
    if (found('新しいチャット プロジェクトなし')) out.push({ key: 'a:chat', group: '操作', label: 'プロジェクトなしで新しいチャット', icon: <MessageSquarePlus className={icon} />, run: (how) => onOpen({ kind: 'chat', project: null, ref: null }, how) })
    if (overlay && found('すべてのプロジェクト 一覧')) out.push({ key: 'a:all', group: '操作', label: 'すべてのプロジェクト', icon: <Search className={icon} />, run: (how) => onOpen(START, how) })
    if (shell.projects?.can_create && found('新しいプロジェクトを作る')) out.push({ key: 'a:create', group: '操作', label: '新しいプロジェクトを作る', icon: <FolderPlus className={icon} />, run: () => setDialog('create') })
    if (shell.projects?.can_clone && found('git clone')) out.push({ key: 'a:clone', group: '操作', label: 'git clone で取り込む', icon: <Download className={icon} />, run: () => setDialog('clone') })
    if (shell.openSettings && found('設定を開く')) out.push({ key: 'a:settings', group: '操作', label: '設定を開く', icon: <Settings className={icon} />, run: () => { overlay?.onClose(); shell.openSettings!() } })
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, files, projects, shell, project, overlay])

  useEffect(() => { setActive(0) }, [query])
  const selected = Math.min(active, hits.length - 1)
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' }) }, [selected])

  const field = <label className="flex items-center gap-2.5 rounded-xl border border-border bg-surface px-3.5 focus-within:border-accent">
    <Search className="size-4.5 shrink-0 text-muted" aria-hidden />
    <input ref={input} value={query} onChange={(event) => setQuery(event.target.value)} role="combobox" aria-expanded={hits.length > 0} aria-controls="finder-results"
      aria-label={project && !overlay ? `${project} の中を検索` : 'プロジェクト・チャットを検索'} autoComplete="off" spellCheck={false}
      placeholder={project && !overlay ? 'このプロジェクトのファイル・チャットを検索' : overlay ? 'タブ・プロジェクト・チャット・ファイルへ移動' : 'プロジェクト・チャットを検索'}
      onKeyDown={(event) => {
        if (event.nativeEvent.isComposing || event.keyCode === 229) return
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault()
          if (hits.length) setActive((selected + (event.key === 'ArrowDown' ? 1 : hits.length - 1)) % hits.length)
        } else if (event.key === 'Enter' && hits[selected]) {
          event.preventDefault()
          hits[selected].run(event.metaKey || event.ctrlKey ? 'tab' : 'here')
        } else if (event.key === 'Escape') {
          if (query) { event.stopPropagation(); setQuery('') } else overlay?.onClose()
        }
      }}
      className="min-w-0 flex-1 bg-transparent py-3 text-[15px] outline-none" />
    {query && <button onClick={() => { setQuery(''); input.current?.focus() }} aria-label="検索を消す" className="shrink-0 rounded p-1 text-muted hover:text-fg"><X className="size-4" aria-hidden /></button>}
  </label>

  const results = <div ref={list} id="finder-results" role="listbox" aria-label="検索結果">
    {hits.map((hit, index) => <div key={hit.key} role="presentation">
      {hits[index - 1]?.group !== hit.group && <p className="px-3 pb-1 pt-3 text-xs font-medium text-muted">{hit.group}</p>}
      <button role="option" aria-selected={index === selected} tabIndex={-1} onMouseMove={() => { if (index !== active) setActive(index) }}
        onClick={(event) => hit.run(event.metaKey || event.ctrlKey ? 'tab' : 'here')}
        className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm ${index === selected ? 'bg-raised' : ''}`}>
        {hit.icon}<span className="min-w-0 truncate">{hit.label}</span>
        {hit.detail && <span className="ml-auto shrink-0 truncate pl-3 text-xs text-muted max-w-[45%]">{hit.detail}</span>}
      </button>
    </div>)}
    {searching && hits.length === 0 && <p className="px-3 py-6 text-center text-sm text-muted">「{query.trim()}」は見つかりませんでした</p>}
  </div>

  const created = dialog && shell.projects && <ProjectDialog kind={dialog} root={shell.projects.root} maxDepth={shell.projects.max_depth ?? 5}
    onClose={() => setDialog(null)} onDone={(name) => { setDialog(null); void shell.refreshProjects().then(() => onOpen({ kind: 'start', project: name, ref: null }, 'here')) }} />

  if (overlay) return <div className="fixed inset-0 z-[70] flex items-start justify-center bg-black/40 p-3 pt-[10vh]" onClick={overlay.onClose}>
    <div role="dialog" aria-modal="true" aria-label="検索・移動" onClick={(event) => event.stopPropagation()}
      className="flex max-h-[75dvh] w-full max-w-xl flex-col rounded-2xl border border-border bg-bg p-2 shadow-2xl">
      {field}
      <div className="min-h-0 flex-1 overflow-y-auto">{results}</div>
      <p className="hidden border-t border-border px-3 pt-2 text-xs text-muted md:block">↑↓ で選ぶ・Enter で開く・Ctrl/⌘+Enter で新しいタブに開く</p>
    </div>
    {created}
  </div>

  return <div className="min-h-0 flex-1 overflow-y-auto">
    <div className="mx-auto w-full max-w-3xl px-4 pb-16 pt-6">
      {project && <div className="mb-4 flex items-center gap-2">
        <button onClick={() => onOpen(START, 'here')} className="-ml-1.5 flex items-center gap-1 rounded-lg px-1.5 py-1 text-sm text-muted hover:text-fg">
          <ArrowLeft className="size-4" aria-hidden />すべてのプロジェクト</button>
      </div>}
      {project && <h2 className="mb-4 break-words text-xl font-semibold" title={project}>{project}</h2>}
      {field}
      {searching ? results : project ? <ProjectHome project={project} shell={shell} kinds={kinds} onOpen={onOpen} />
        : <Root shell={shell} projects={projects} onOpen={onOpen} onDialog={setDialog} />}
    </div>
    {created}
  </div>
}

function Heading({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return <div className="mb-1.5 mt-7 flex flex-wrap items-center gap-x-2 gap-y-1"><h3 className="flex-1 whitespace-nowrap text-sm font-medium text-muted">{children}</h3>{action}</div>
}

const small = 'flex items-center whitespace-nowrap gap-1.5 rounded-lg px-2 py-1 text-xs text-muted hover:bg-raised hover:text-fg'

/** Rows of conversations: hidden ones on request, long lists cut until asked for. */
function Chats({ title, items, shell, onOpen, showProject, ordered, refresh }: {
  refresh?: boolean
  title: string; items: Conversation[]; shell: Shell; onOpen: (place: Place, how: How) => void; showProject?: boolean; ordered?: boolean
}) {
  const [hidden, setHidden] = useState(false)
  const [all, setAll] = useState(false)
  const count = items.filter((item) => item.hidden).length
  const listed = items.filter((item) => hidden || !item.hidden)
  const shown = all ? listed : listed.slice(0, 12)
  if (!items.length) return null
  return <section>
    <Heading action={<>
      {count > 0 && <button onClick={() => setHidden((value) => !value)} aria-pressed={hidden} className={small}><Eye className="size-3.5" aria-hidden />{hidden ? '非表示の会話を隠す' : `非表示の会話も表示（${count}）`}</button>}
      {refresh && shell.discover && <button onClick={shell.discover} disabled={shell.discovering} title="Codex・Claude Code の端末で始めた会話を探します" className={`${small} disabled:opacity-50`}>
        <RefreshCw className={`size-3.5 ${shell.discovering ? 'animate-spin' : ''}`} aria-hidden />会話一覧を更新</button>}
    </>}>{title}</Heading>
    <ChatList items={shown} shell={shell} showProject={showProject} ordered={ordered} onOpen={(item, how) => onOpen(chatPlace(item), how)} />
    {listed.length > shown.length && <button onClick={() => setAll(true)} className={`${small} mt-1`}><ChevronDown className="size-3.5" aria-hidden />残り {listed.length - shown.length} 件を表示</button>}
  </section>
}

function Root({ shell, projects, onOpen, onDialog }: {
  shell: Shell; projects: Project[]; onOpen: (place: Place, how: How) => void; onDialog: (kind: 'create' | 'clone') => void
}) {
  const names = new Set(projects.map((item) => item.name))
  const copies = new Map<string, Project[]>()
  const main = projects.filter((item) => {
    const source = copyOf(item.name)
    if (!source || !names.has(source)) return true
    copies.set(source, [...copies.get(source) ?? [], item])
    return false
  })
  const pinned = shell.conversations.filter((item) => item.pinned && !item.hidden)
  const recent = shell.conversations.filter((item) => item.project && !item.pinned && !item.hidden).sort((a, b) => b.updated_at - a.updated_at).slice(0, 6)
  const can = shell.projects
  return <>
    <Heading action={<>
      {can?.can_create && <button onClick={() => onDialog('create')} className={small}><FolderPlus className="size-3.5" aria-hidden />新しいプロジェクト</button>}
      {can?.can_clone && <button onClick={() => onDialog('clone')} className={small}><Download className="size-3.5" aria-hidden />git clone</button>}
    </>}>プロジェクト</Heading>
    {!can && <p className="py-3 text-sm text-muted">読み込み中…</p>}
    {can && !projects.length && <p className="rounded-xl border border-dashed border-border p-5 text-sm text-muted">
      プロジェクトはまだありません。{can.can_create ? '「新しいプロジェクト」で作るか、' : ''}{can.root} にフォルダを置くと、ここに出ます。</p>}
    <ul className="grid gap-2 grid-cols-[repeat(auto-fill,minmax(min(100%,17rem),1fr))]">
      {main.map((item) => <ProjectCard key={item.name} project={item} copies={copies.get(item.name) ?? []} shell={shell} onOpen={onOpen} />)}
    </ul>
    <button onClick={(event) => onOpen({ kind: 'chat', project: null, ref: null }, event.ctrlKey || event.metaKey ? 'tab' : 'here')}
      className="mt-3 flex w-full items-center gap-3 rounded-xl border border-dashed border-border px-3.5 py-3 text-left hover:border-accent">
      <MessageSquarePlus className="size-5 shrink-0 text-accent" aria-hidden />
      <span><span className="block text-sm font-medium">プロジェクトなしで新しいチャット</span><span className="block text-xs text-muted">ファイルを使わない相談や質問に</span></span>
    </button>
    <Chats title="ピン留め" items={pinned} shell={shell} onOpen={onOpen} showProject ordered />
    <Chats title="最近のチャット" refresh items={recent} shell={shell} onOpen={onOpen} showProject />
    <Chats title="プロジェクトなしのチャット" refresh={!recent.length} items={shell.conversations.filter((item) => !item.project && !item.pinned)} shell={shell} onOpen={onOpen} ordered />
  </>
}

function ProjectCard({ project, copies, shell, onOpen }: { project: Project; copies: Project[]; shell: Shell; onOpen: (place: Place, how: How) => void }) {
  const [open, setOpen] = useState(false)
  const chats = shell.conversations.filter((item) => item.project === project.name && !item.hidden)
  const running = chats.some((item) => item.active_run)
  const go = (name: string) => (event: React.MouseEvent) => onOpen({ kind: 'start', project: name, ref: null }, event.ctrlKey || event.metaKey || event.button === 1 ? 'tab' : 'here')
  const folder = project.name.includes('/') ? project.name.slice(0, project.name.lastIndexOf('/')) : ''
  return <li className="min-w-0 rounded-xl border border-border bg-bg hover:border-accent">
    <button onClick={go(project.name)} onAuxClick={(event) => { if (event.button === 1) go(project.name)(event) }} aria-label={project.name} title={project.name}
      className="flex w-full items-center gap-3 px-3.5 py-3 text-left">
      <Folder className="size-5 shrink-0 text-accent" aria-hidden />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2 text-sm font-medium"><span className="truncate">{shortName(project.name)}</span>
          {running && <span className="size-2 shrink-0 animate-pulse rounded-full bg-accent" aria-label="応答中" />}</span>
        <span className="block truncate text-xs text-muted">{[folder, project.git ? project.git.branch : 'gitなし', project.git?.changes ? `変更 ${project.git.changes}` : '', chats.length ? `チャット ${chats.length}` : ''].filter(Boolean).join(' · ')}</span>
      </span>
      <ChevronRight className="size-4 shrink-0 text-muted" aria-hidden />
    </button>
    {copies.length > 0 && <div className="border-t border-border px-2 py-1">
      <button onClick={() => setOpen((value) => !value)} aria-expanded={open} className={small}><Copy className="size-3.5" aria-hidden />作業コピー {copies.length}<ChevronDown className={`size-3.5 ${open ? 'rotate-180' : ''}`} aria-hidden /></button>
      {open && <ul>{copies.map((copy) => <li key={copy.name}><button onClick={go(copy.name)} className="w-full truncate rounded-lg px-2 py-1.5 text-left text-xs hover:bg-raised">{shortName(copy.name)}</button></li>)}</ul>}
    </div>}
  </li>
}

function ProjectHome({ project, shell, kinds, onOpen }: { project: string; shell: Shell; kinds: ReturnType<typeof projectKinds>; onOpen: (place: Place, how: How) => void }) {
  const chats = shell.conversations.filter((item) => item.project === project)
    .sort((a, b) => Number(b.pinned) - Number(a.pinned))
  const info = shell.projects?.projects.find((item) => item.name === project)
  return <>
    <ul className="mt-4 grid gap-2 grid-cols-[repeat(auto-fill,minmax(min(100%,10.5rem),1fr))]">
      {kinds.map((kind) => {
        const { icon: Icon, label, about } = KIND[kind]
        return <li key={kind}><button onClick={(event) => onOpen({ kind, project, ref: null }, event.ctrlKey || event.metaKey ? 'tab' : 'here')}
          onAuxClick={(event) => { if (event.button === 1) onOpen({ kind, project, ref: null }, 'tab') }}
          className="flex h-full w-full flex-col items-start gap-1 rounded-xl border border-border px-3.5 py-3 text-left hover:border-accent">
          <Icon className="mb-0.5 size-5 text-accent" aria-hidden />
          <span className="text-sm font-medium">{kind === 'chat' ? '新しいチャット' : label}{kind === 'git' && info?.git?.changes ? <span className="ml-1.5 text-xs font-normal text-muted">{info.git.changes}件</span> : null}</span>
          <span className="text-xs leading-relaxed text-muted">{about}</span>
        </button></li>
      })}
    </ul>
    <Chats title="このプロジェクトのチャット" refresh items={chats} shell={shell} onOpen={onOpen} ordered />
    {!chats.length && <p className="mt-6 text-sm text-muted">このプロジェクトのチャットはまだありません。</p>}
  </>
}
