import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowRight, CheckSquare, ChevronRight, ChevronsDownUp, Columns2, CopyPlus, ExternalLink, Download, Eye, FilePlus, FolderInput, FolderPlus, FolderTree, List, ListChecks, MoreHorizontal, PenTool, Pencil, Play, Presentation, RefreshCw, Save, Sparkles, SquarePen, Trash2, Upload, X } from 'lucide-react'
import { api, ApiError, type AiContextPack, type BlueprintAsset, type CompileResult, type NoteIndex, type ProjectSearchResult } from '../api'
import NoteMarkdown from './NoteMarkdown'
import Tree, { FILE_DRAG, type Entry } from './Tree'
import { below, Menu, MenuItem, MenuLine, shortName, type Point } from './ui'
import { closeFolders, filesChanged, folderMoved, reveal, setFolderOpen, useFilesVersion } from '../treeState'
import { extractOutline, type EditorSelection } from './Editor'
import { emptyInkSvg, isInkNote, renderInkToPng } from './InkNote'
import { isMarp, type DeckSpec } from '../deckSpec'
import type { Shell } from '../shell'
import type { FileJump } from './Pane'
import { PREVIEW, Resizer, TREE, useWidth, widthVar } from '../resize'

const Editor = lazy(() => import('./Editor'))
const PdfView = lazy(() => import('./PdfView'))
const Presenter = lazy(() => import('./Presenter'))
const MarpPreview = lazy(() => import('./MarpPreview'))
const ImageView = lazy(() => import('./ImageView'))
const InkNote = lazy(() => import('./InkNote'))

const SAVED = 'omni.docs'
// Below this width of the pane there is no split preview
const ROOMY = 896
// Below this one the file list and the file take turns
const MID = 560
// Links to a line are followed once, also when their tab is loaded again
const followed = new Set<number>()
type View = 'edit' | 'split' | 'preview'
type SideTab = 'files' | 'outline'
type Loaded = { path: string; text: string; hash: string | null; truncated: boolean; serial: number }
type Other = { path: string; kind: 'image' | 'pdf' | 'binary'; tooLarge: boolean }
/** `from`: what is renamed, copied or moved. A move asks only for the folder. */
type Form = { kind: 'file' | 'folder' | 'rename' | 'copy' | 'move'; value: string; from?: Entry[] }
const FORM: Record<Form['kind'], { label: string; button: string }> = {
  file: { label: '新しいファイルのパス', button: '作成' }, folder: { label: '新しいフォルダのパス', button: '作成' },
  rename: { label: '新しいパス', button: '変更' }, copy: { label: '複製先のパス', button: '複製' }, move: { label: '移動先のフォルダ', button: '移動' },
}

type Saved = { showHidden?: boolean; beside?: boolean; mid?: boolean }
function remembered(): Saved {
  try {
    const value = JSON.parse(localStorage.getItem(SAVED) ?? '{}')
    return value && typeof value === 'object' ? value : {}
  } catch {
    return {}
  }
}

function remember(value: Saved) {
  try { localStorage.setItem(SAVED, JSON.stringify({ ...remembered(), ...value })) } catch { /* storage disabled or full */ }
}

const isCompiled = (path: string) => /\.(typ|tex)$/i.test(path)
const isMarkdown = (path: string) => /\.(md|markdown|mdx)$/i.test(path)
const isSvg = (path: string) => /\.svg$/i.test(path)
const folderOf = (path: string) => path.includes('/') ? path.slice(0, path.lastIndexOf('/') + 1) : ''
const inside = (path: string, folder: string) => path.startsWith(`${folder}/`)
const covers = (entry: string, path: string) => path === entry || inside(path, entry)
/** Without what is in a folder that is there itself */
const outermost = (entries: Entry[]) => entries.filter((entry) => !entries.some((other) => other.folder && inside(entry.path, other.path)))
const sizeText = (size: number) => size >= 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MiB` : size >= 1024 ? `${(size / 1024).toFixed(1)} KiB` : `${size} B`

function snippetAround(fullText: string, sel: EditorSelection | null): { range: string; text: string } {
  if (sel && sel.text.trim()) {
    return { range: `${sel.fromLine}〜${sel.toLine}行`, text: sel.text.slice(0, 6000) }
  }
  const lines = fullText.split('\n')
  const center = sel ? sel.fromLine - 1 : 0
  const start = Math.max(0, center - 40)
  const end = Math.min(lines.length, center + 40)
  return { range: `${start + 1}〜${end}行`, text: lines.slice(start, end).join('\n').slice(0, 6000) }
}

type PendingJump = { path: string; line?: number; endLine?: number; heading?: string; page?: number; tick: number }

function findHeadingLine(text: string, heading: string): number {
  const needle = heading.trim()
  const lower = needle.toLowerCase()
  const lines = text.split('\n')
  return lines.findIndex((value) => {
    if (needle.startsWith('^')) return value.trimEnd().endsWith(needle)
    const stripped = value
      .replace(/^#{1,6}\s+/, '')
      .replace(/^=+\s+/, '')
      .replace(/^\\(?:chapter|section|subsection|subsubsection)\*?\{([^}]+)\}.*$/, '$1')
      .replace(/\s+#+\s*$/, '')
      .trim()
    return stripped === needle || stripped.toLowerCase() === lower
  })
}

export default function DocsView({ project, path, jump: target, width, visible, shell, onPath, onMoved, onDirty, onAskAi }: {
  project: string
  /** The file of this tab; null shows only the file list */
  path: string | null
  jump: FileJump | null
  width: number
  visible: boolean
  shell: Shell
  /** Show another file in this tab; false when the user kept unsaved edits */
  onPath: (path: string | null) => boolean
  onMoved: (from: string, to: string | null) => void
  onDirty: (dirty: boolean) => void
  onAskAi: (pack: AiContextPack) => void
}) {
  const { onError } = shell
  const canEdit = !!shell.config?.allow_file_edit
  const canCompile = !!shell.config?.allow_compile
  const onProjectsChanged = shell.refreshProjects
  const roomy = width >= ROOMY
  const mid = width >= MID
  const [showHidden, setShowHidden] = useState(() => remembered().showHidden === true)
  const [sideTab, setSideTab] = useState<SideTab>('files')
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [other, setOther] = useState<Other | null>(null)
  const [loading, setLoading] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [dirty, setDirtyState] = useState(false)
  // The shell asks before closing or moving a tab with unsaved edits, so it must know at once
  const setDirty = (value: boolean) => { setDirtyState(value); onDirty(value) }
  const [saving, setSaving] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [preview, setPreview] = useState('')
  const [view, setView] = useState<View>('split')
  // With room the list stays beside the file, as it was left; without, it covers it only while a file is being chosen
  const [treeBeside, setTreeBeside] = useState(() => remembered().beside !== false)
  const [treeMid, setTreeMid] = useState(() => remembered().mid === true)
  const [treeOver, setTreeOver] = useState(false)
  const treeOpen = path === null || (roomy ? treeBeside : mid ? treeMid : treeOver)
  const besideFile = roomy || (mid && path !== null)
  const setTreeOpen = (value: boolean) => {
    if (roomy) { setTreeBeside(value); remember({ beside: value }) }
    else if (mid) { setTreeMid(value); remember({ mid: value }) }
    else setTreeOver(value)
  }
  // The rest of the window beside this pane
  const sideWidth = Math.max(0, window.innerWidth - width)
  const tree = useWidth('tree', TREE, sideWidth)
  const previewSize = useWidth('preview', PREVIEW, sideWidth + (treeOpen ? tree.width : 0))
  const [version, setVersion] = useState(0)
  const listVersion = useFilesVersion(project)
  const refreshFiles = () => { setVersion((value) => value + 1); filesChanged(project) }
  const [checked, setChecked] = useState<ReadonlyMap<string, boolean>>(new Map())
  const [selecting, setSelecting] = useState(false)
  const [menu, setMenu] = useState<{ entry: Entry; at: Point } | null>(null)
  const lastChecked = useRef<string | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const [noteIndex, setNoteIndex] = useState<NoteIndex>({ notes: [], paths: [], backlinks: [], results: [], truncated: false })
  const [query, setQuery] = useState('')
  const [codeSearch, setCodeSearch] = useState<ProjectSearchResult | null>(null)
  const [indexError, setIndexError] = useState<string | null>(null)
  const [pendingJump, setPendingJump] = useState<PendingJump | null>(null)
  const [pdfJump, setPdfJump] = useState<{ page: number; tick: number } | null>(null)
  const [form, setForm] = useState<Form | null>(null)
  const [folder, setFolder] = useState<string | null>(null)
  const [built, setBuilt] = useState<{ key: string; result: CompileResult } | null>(null)
  const [building, setBuilding] = useState(false)
  const [buildError, setBuildError] = useState<string | null>(null)
  const [pdfVersion, setPdfVersion] = useState(0)
  const [logOpen, setLogOpen] = useState(false)
  const [jump, setJump] = useState<{ line: number; endLine?: number; tick: number } | null>(null)
  const [selection, setSelection] = useState<EditorSelection | null>(null)
  const [rawInk, setRawInk] = useState(false)
  const [moreOpen, setMoreOpen] = useState(false)
  const moreRef = useRef<HTMLDivElement>(null)
  const buildSerial = useRef(0)
  const [presenting, setPresenting] = useState<DeckSpec | null>(null)
  const uploadInput = useRef<HTMLInputElement>(null)
  const text = useRef('')
  // For taking a move back later, when this tab may show something else
  const now = useRef({ path, dirty })
  now.current = { path, dirty }
  const serial = useRef(0)
  const previewTimer = useRef<number | undefined>(undefined)

  useEffect(() => {
    if (!target || followed.has(target.tick)) return
    followed.add(target.tick)
    setPendingJump({ path: target.path, line: target.line, endLine: target.endLine, heading: target.heading, page: target.page, tick: target.tick })
    setTreeOver(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target?.tick])

  const editable = canEdit && !!loaded && !loaded.truncated && loaded.hash !== null
  const listed = (file: { path: string }) => showHidden || !file.path.split('/').some((part) => part.startsWith('.'))
  const searchResults = noteIndex.results.filter(listed)
  const backlinks = noteIndex.backlinks.filter(listed)

  const outline = useMemo(() => (loaded ? extractOutline(loaded.path, preview) : []), [loaded, preview])

  useEffect(() => {
    if (!visible) return
    let active = true
    const refresh = () => {
      if (document.hidden) return
      api.notes(project, path ?? '', query).then((data) => {
        if (active) { setNoteIndex(data); setIndexError(null) }
      }).catch((error) => { if (active) setIndexError(error instanceof Error ? error.message : '索引を読み込めません') })
    }
    const timer = window.setTimeout(refresh, query ? 250 : 0)
    const interval = window.setInterval(refresh, 15000)
    return () => { active = false; window.clearTimeout(timer); window.clearInterval(interval) }
  }, [project, path, version, query, visible])

  useEffect(() => {
    if (!query.trim()) { setCodeSearch(null); return }
    let active = true
    const timer = window.setTimeout(() => {
      api.searchProject(project, query, 'all', showHidden).then((res) => { if (active) setCodeSearch(res) }).catch(() => {})
    }, 240)
    return () => { active = false; window.clearTimeout(timer) }
  }, [project, query, showHidden])

  useEffect(() => {
    if (!pendingJump) return
    if (loaded && loaded.path === pendingJump.path) {
      if (pendingJump.line) {
        setJump({ line: pendingJump.line, endLine: pendingJump.endLine, tick: pendingJump.tick })
        setView((current) => (current === 'preview' ? 'edit' : current))
      } else if (pendingJump.heading) {
        const line = findHeadingLine(loaded.text, pendingJump.heading)
        if (line >= 0) {
          setJump({ line: line + 1, tick: pendingJump.tick })
          setView((current) => (current === 'preview' ? 'edit' : current))
        }
      }
      setPendingJump(null)
    } else if (other?.kind === 'pdf' && other.path === pendingJump.path && pendingJump.page) {
      setPdfJump({ page: pendingJump.page, tick: pendingJump.tick })
      setPendingJump(null)
    }
  }, [pendingJump, loaded, other])

  useEffect(() => { if (path) reveal(project, path) }, [project, path])
  useEffect(() => { setChecked(new Map()); setSelecting(false) }, [project])

  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault() }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  const load = useCallback(async (target: string, file: string) => {
    window.clearTimeout(previewTimer.current)
    const current = ++serial.current
    setLoaded(null); setOther(null); setJump(null); setPdfJump(null)
    setLoading(true); setProblem(null); setConflict(false); setSelection(null); setRawInk(false)
    try {
      const data = await api.fileFull(target, file)
      if (current !== serial.current) return
      if (data.kind === 'text') {
        text.current = data.text
        setPreview(data.text)
        setOther(null)
        setLoaded({ path: file, text: data.text, hash: data.hash ?? null, truncated: data.truncated, serial: current })
      } else {
        setLoaded(null)
        setOther({ path: file, kind: data.kind, tooLarge: data.kind !== 'binary' && data.too_large })
      }
      setDirty(false)
    } catch (error) {
      if (current !== serial.current) return
      if (error instanceof ApiError && error.status === 401) { onError(error); return }
      setLoaded(null); setOther(null); setJump(null); setPdfJump(null); setDirty(false)
      setProblem(error instanceof Error ? error.message : '読み込めませんでした')
    } finally {
      if (current === serial.current) setLoading(false)
    }
  }, [onError])

  useEffect(() => {
    if (path) void load(project, path)
    else { serial.current++; setLoaded(null); setOther(null); setProblem(null); setDirty(false); setLoading(false) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project, path, load])

  const compile = useCallback(async (target: string, file: string) => {
    const current = ++buildSerial.current
    setBuilding(true); setBuildError(null)
    try {
      const result = await api.compile(target, file)
      if (current !== buildSerial.current) return
      setBuilt({ key: `${target}:${file}`, result })
      if (result.ok) setPdfVersion((value) => value + 1)
    } catch (error) {
      if (current !== buildSerial.current) return
      if (error instanceof ApiError && error.status === 401) onError(error)
      else setBuildError(error instanceof Error ? error.message : 'コンパイルできませんでした')
    } finally {
      if (current === buildSerial.current) setBuilding(false)
    }
  }, [onError])

  const loadedKey = loaded ? `${loaded.path}:${loaded.serial}` : null
  useEffect(() => {
    buildSerial.current++
    setBuilt(null); setBuildError(null); setBuilding(false); setLogOpen(false)
    if (canCompile && loaded && isCompiled(loaded.path)) void compile(project, loaded.path)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadedKey, canCompile, compile])

  const leave = () => !dirty || window.confirm('保存していない変更があります。破棄して移動しますか？')

  function open(next: string, heading = '', targetLine?: number) {
    let line = targetLine
    let endLine: number | undefined
    let frag = heading
    if (!line && frag) {
      const m = frag.match(/^L(\d+)(?:-L?(\d+))?$/i)
      if (m) {
        line = Number(m[1])
        endLine = m[2] ? Number(m[2]) : undefined
        frag = ''
      }
    }
    setFolder(null)
    if (next === path) {
      if (line || frag) setPendingJump({ path: next, line, endLine, heading: frag || undefined, tick: Date.now() })
      return
    }
    if (!onPath(next)) return
    if (path === null && mid && !roomy) setTreeOpen(true) // the list it was chosen from stays
    setPendingJump(line || frag ? { path: next, line, endLine, heading: frag || undefined, tick: Date.now() } : null)
    setForm(null)
    setTreeOver(false)
  }

  /** From the lists: with Ctrl/⌘ or the middle button the file opens in a tab of its own. */
  const choose = (next: string, newTab?: boolean) => { if (newTab) shell.openFile({ project, path: next }); else open(next) }

  function changed(value: string) {
    text.current = value
    setDirty(true)
    window.clearTimeout(previewTimer.current)
    previewTimer.current = window.setTimeout(() => setPreview(value), 250)
  }
  useEffect(() => () => window.clearTimeout(previewTimer.current), [])

  async function save(overwrite = false) {
    if (!loaded || !editable || saving) return
    const savingSerial = serial.current
    setSaving(true); setProblem(null)
    try {
      let base = loaded.hash
      if (overwrite) {
        const latest = await api.fileFull(project, loaded.path)
        if (latest.kind !== 'text' || !latest.hash) throw new Error('現在のファイルはテキストとして保存できません。読み込み直してください')
        base = latest.hash
      }
      const sent = text.current
      const result = await api.saveFile(project, loaded.path, sent, base)
      if (savingSerial !== serial.current) return
      setLoaded((value) => value && value.path === result.path ? { ...value, hash: result.hash } : value)
      setDirty(text.current !== sent)
      setConflict(false)
      refreshFiles()
      void onProjectsChanged()
      if (canCompile && isCompiled(result.path)) void compile(project, result.path)
    } catch (error) {
      if (savingSerial !== serial.current) return
      if (error instanceof ApiError && error.status === 409) setConflict(true)
      else if (error instanceof ApiError && error.status === 401) onError(error)
      else setProblem(error instanceof Error ? error.message : '保存できませんでした')
    } finally {
      setSaving(false)
    }
  }

  async function createInkNote() {
    if (!canEdit || !leave()) return
    const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 12)
    const prefix = folder ? `${folder}/` : folderOf(path ?? '')
    const name = `${prefix}note-${stamp}.ink.svg`
    try {
      await api.saveFile(project, name, emptyInkSvg(), null, true)
      setDirty(false)
      onPath(name)
      refreshFiles()
      void onProjectsChanged()
      setTreeOver(false)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onError(error)
      else setProblem(error instanceof Error ? error.message : '手書きノートを作成できませんでした')
    }
  }

  async function uploadFiles(fileList: FileList | File[], to?: string) {
    if (!canEdit) return
    const items = Array.from(fileList)
    if (!items.length) return
    setUploading(true); setProblem(null)
    const destFolder = to ?? folder ?? folderOf(path ?? '').replace(/\/$/, '')
    try {
      let lastUploaded: string | null = null
      for (const file of items) {
        const res = await api.uploadProjectFile(project, file, file.name, destFolder, false)
        lastUploaded = res.path
      }
      refreshFiles()
      void onProjectsChanged()
      if (lastUploaded && !dirty) open(lastUploaded)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onError(error)
      else setProblem(error instanceof Error ? error.message : 'アップロードに失敗しました')
    } finally {
      setUploading(false)
    }
  }

  const failed = (error: unknown, fallback: string) => {
    if (error instanceof ApiError && error.status === 401) onError(error)
    else setProblem(error instanceof Error ? error.message : fallback)
  }

  /** Move or rename; what was done can be taken back. False when nothing or only a part was moved. */
  async function relocate(moves: { from: string; to: string }[], undoing = false): Promise<boolean> {
    const { path: opened, dirty: unsaved } = now.current
    if (unsaved && opened && moves.some(({ from }) => covers(from, opened))) {
      setProblem('開いているファイルに保存していない変更があります。移動・改名の前に保存してください')
      return false
    }
    const done: typeof moves = []
    try {
      for (const move of moves) {
        await api.moveFile(project, move.from, move.to)
        done.push(move)
        folderMoved(project, move.from, move.to)
        onMoved(move.from, move.to)
        setFolder((value) => value !== null && covers(move.from, value) ? move.to + value.slice(move.from.length) : value)
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) setProblem('移動する項目か、移動先のフォルダが見つかりません')
      else failed(error, '移動できませんでした')
    }
    if (done.length) {
      setChecked(new Map())
      refreshFiles()
      void onProjectsChanged()
      const back = done.map(({ from, to }) => ({ from: to, to: from })).reverse()
      const name = done.length === 1 ? `「${shortName(done[0].from)}」` : `${done.length}件`
      const renamed = done.length === 1 && folderOf(done[0].from) === folderOf(done[0].to)
      shell.notify(undoing ? '元に戻しました' : `${name}を${renamed ? '改名' : '移動'}しました`, undoing ? undefined : () => void relocate(back, true))
    }
    return done.length === moves.length
  }

  function moveInto(entries: Entry[], destination: string) {
    const moves = outermost(entries).map(({ path: from }) => ({ from, to: `${destination ? `${destination}/` : ''}${shortName(from)}` }))
      .filter(({ from, to }) => from !== to && from !== destination)
    return moves.length ? relocate(moves) : Promise.resolve(true)
  }

  function dropped(data: DataTransfer, destination: string) {
    if (!data.types.includes(FILE_DRAG)) { if (data.files.length) void uploadFiles(data.files, destination); return }
    const drag = JSON.parse(data.getData(FILE_DRAG)) as { project: string; entries: Entry[] }
    if (drag.project !== project) setProblem('別のプロジェクトへは移動できません')
    else void moveInto(drag.entries, destination)
  }

  async function submitForm() {
    if (!form) return
    const value = form.value.trim().replace(/^\/+|\/+$/g, '')
    if (!value && form.kind !== 'move') return
    const from = form.from ?? []
    try {
      if (form.kind === 'move' || form.kind === 'rename') {
        if (await (form.kind === 'move' ? moveInto(from, value) : relocate([{ from: from[0].path, to: value }]))) setForm(null)
        return
      }
      if (form.kind === 'folder') {
        await api.makeFolder(project, value)
        reveal(project, value)
      } else if (form.kind === 'file') {
        if (!leave()) return
        const initial = isInkNote(value) ? emptyInkSvg() : ''
        await api.saveFile(project, value, initial, null, true)
        setDirty(false)
        onPath(value)
      } else {
        await api.copyFile(project, from[0].path, value)
        open(value)
      }
      setForm(null)
      refreshFiles()
      void onProjectsChanged()
    } catch (error) {
      failed(error, '操作に失敗しました')
    }
  }

  async function remove(entries: Entry[]) {
    const targets = outermost(entries)
    if (!targets.length) return
    let done = 0
    try {
      const inner = new Map<string, number>()
      let files = 0, folders = 0, size = 0
      for (const item of targets) if (item.folder) {
        const summary = await api.folderSummary(project, item.path)
        inner.set(item.path, summary.files + summary.folders)
        files += summary.files; folders += summary.folders; size += summary.size
      }
      const opened = !!path && targets.some((item) => covers(item.path, path))
      const names = targets.length === 1 ? `${targets[0].folder ? 'フォルダ' : ''}「${targets[0].path}」` : `次の${targets.length}件`
      const detail = files + folders ? `中のファイル${files}件・フォルダ${folders}件（${sizeText(size)}）もすべて削除します。` : ''
      const unsaved = opened && dirty ? '開いているファイルの保存していない変更も失われます。' : ''
      const listing = targets.length > 1 ? `\n\n${targets.slice(0, 10).map((item) => `・${item.path}${item.folder ? '/' : ''}`).join('\n')}${targets.length > 10 ? `\n…ほか${targets.length - 10}件` : ''}` : ''
      if (!window.confirm(`${names}を削除しますか？${detail}${unsaved}この操作は元に戻せません。${listing}`)) return
      for (const item of targets) {
        await api.deleteFile(project, item.path, inner.get(item.path) || undefined)
        done++
        if (path && covers(item.path, path)) setDirty(false)
        folderMoved(project, item.path, null)
        onMoved(item.path, null)
        setFolder((value) => value !== null && covers(item.path, value) ? null : value)
      }
    } catch (error) {
      failed(error, '削除できませんでした')
    }
    if (!done) return
    setChecked(new Map())
    refreshFiles()
    void onProjectsChanged()
  }

  const selected: Entry[] = [...checked].map(([at, isFolder]) => ({ path: at, folder: isFolder }))
  const current: Entry[] = folder ? [{ path: folder, folder: true }] : path ? [{ path, folder: false }] : []

  function check(entry: Entry, range: boolean) {
    const next = new Map(checked)
    const rows = [...list.current?.querySelectorAll<HTMLInputElement>('input[data-entry]:not(:disabled)') ?? []]
    const at = (name: string | null) => rows.findIndex((row) => row.dataset.entry === name)
    const [from, to] = [at(lastChecked.current ?? folder ?? path), at(entry.path)]
    if (range && from >= 0 && to >= 0) {
      for (const row of rows.slice(Math.min(from, to), Math.max(from, to) + 1)) next.set(row.dataset.entry!, 'folder' in row.dataset)
    } else {
      if (!next.delete(entry.path)) next.set(entry.path, entry.folder)
      lastChecked.current = entry.path
    }
    setChecked(next)
  }
  const uncheck = () => { setChecked(new Map()); setSelecting(false) }

  const [typstMenu, setTypstMenu] = useState<Point | null>(null)
  const [typstTemplates, setTypstTemplates] = useState<BlueprintAsset[] | null>(null)

  async function createFromTypstTemplate(tpl: BlueprintAsset) {
    setTypstMenu(null)
    if (!leave()) return
    const dir = folder ? `${folder}/` : folderOf(path ?? '')
    const stem = (tpl.defaultFilename || `${tpl.id}.typ`).replace(/\.typ$/i, '')
    const stamp = new Date().toISOString().slice(0, 10)
    const target = `${dir}${stem}-${stamp}.typ`
    try {
      await api.saveFile(project, target, tpl.content, null, true)
      setDirty(false)
      onPath(target)
      refreshFiles()
      void onProjectsChanged()
    } catch (error) {
      failed(error, 'テンプレートから作成できませんでした')
    }
  }

  const rename = (entry: Entry) => setForm({ kind: 'rename', value: entry.path, from: [entry] })
  const duplicate = (entry: Entry) => setForm({ kind: 'copy', value: entry.path.replace(/(\.[^./]+)?$/, '-copy$1'), from: [entry] })
  const openTabs = (entries: Entry[]) => { for (const entry of entries) if (!entry.folder) choose(entry.path, true) }
  const folderNames = useMemo(() => {
    const names = new Set<string>()
    for (const file of noteIndex.paths) for (let at = folderOf(file).slice(0, -1); at && !names.has(at); at = folderOf(at).slice(0, -1)) names.add(at)
    return [...names].sort()
  }, [noteIndex.paths])

  function askAiAboutEditor() {
    if (!loaded) return
    const { range, text: excerpt } = snippetAround(text.current, selection)
    onAskAi({
      sourceLabel: `${project}/${loaded.path} (${range})`,
      project,
      mode: 'code',
      summary: `${loaded.path} の ${range}（${excerpt.length}文字のみ抜粋）`,
      promptPrefix: `対象ファイル: \`${project}/${loaded.path}\`（${range}）\n\n\`\`\`\n${excerpt}\n\`\`\``,
      presets: [
        { label: 'この範囲を説明', prompt: 'この範囲の仕組みと注意点を簡潔に説明してください。' },
        { label: '改善・リファクタ案', prompt: 'この範囲をわかりやすく堅牢に改善する具体的な修正案を出してください。' },
        { label: 'バグや抜けを確認', prompt: 'エッジケースやバグの可能性を指摘してください。' },
      ],
    })
  }

  async function askAiAboutPdfPage(pageNum: number) {
    if (!other) return
    let extracted = ''
    try {
      const res = await api.pdfPageText(project, other.path, pageNum)
      extracted = res.text.trim()
    } catch { /* fall back to image */ }
    const hasText = extracted.length >= 20
    onAskAi({
      sourceLabel: `PDF: ${other.path} (${pageNum}頁)`,
      project,
      mode: 'chat',
      summary: hasText ? `${pageNum}頁目の抽出テキスト（${Math.min(extracted.length, 6000)}文字）` : `${pageNum}頁目の画像スナップショット（1頁のみ）`,
      promptPrefix: hasText
        ? `PDF \`${project}/${other.path}\` の ${pageNum}ページ目の内容:\n\n${extracted.slice(0, 6000)}`
        : `PDF \`${project}/${other.path}\` の ${pageNum}ページ目の画像を添付します。`,
      imageBlob: hasText ? undefined : async () => {
        const res = await fetch(api.pdfPagePngUrl(project, other.path, pageNum), { credentials: 'same-origin' })
        if (!res.ok) return null
        return { blob: await res.blob(), name: `${other.path.split('/').pop()}-p${pageNum}.png` }
      },
      presets: [
        { label: 'このページを要約', prompt: 'このページの要点を箇条書きで簡潔にまとめてください。' },
        { label: '数式・定義を解説', prompt: 'このページに出てくる数式や定義を噛み砕いて説明してください。' },
        { label: 'Typst / Markdown 化', prompt: 'このページの内容を整理した Markdown（数式は LaTeX）に書き起こしてください。' },
      ],
    })
  }

  function askAiAboutInk(svg: string, pageIndex: number) {
    if (!loaded) return
    onAskAi({
      sourceLabel: `手書きノート: ${loaded.path} (${pageIndex + 1}頁)`,
      project,
      mode: 'chat',
      summary: `${loaded.path} の ${pageIndex + 1}頁目の手書き画像`,
      promptPrefix: `手書きノート \`${project}/${loaded.path}\`（${pageIndex + 1}ページ目）の画像です。`,
      imageBlob: async () => {
        const blob = await renderInkToPng(svg)
        return blob ? { blob, name: `${loaded.path.split('/').pop()}-p${pageIndex + 1}.png` } : null
      },
      presets: [
        { label: 'Typst に清書', prompt: 'この手書きノートを読み取り、そのまま使える綺麗な Typst コードに変換してください。' },
        { label: 'Markdown に整理', prompt: 'この手書きノートを読み取り、見出し・箇条書き・数式付きの Markdown に整理してください。' },
        { label: '内容をチェック・質問', prompt: '手書きの数式やメモに誤りや飛躍がないか確認して教えてください。' },
      ],
    })
  }

  const ink = !!loaded && isInkNote(loaded.path) && !rawInk
  const compiled = !!loaded && canCompile && isCompiled(loaded.path)
  const build = built && loaded && built.key === `${project}:${loaded.path}` ? built.result : null
  const svg = !!loaded && isSvg(loaded.path) && !ink
  const svgUrl = useMemo(() => svg && !loaded?.truncated ? URL.createObjectURL(new Blob([preview], { type: 'image/svg+xml' })) : null,
    [svg, loaded?.truncated, preview])
  useEffect(() => () => { if (svgUrl) URL.revokeObjectURL(svgUrl) }, [svgUrl])
  const hasPreview = !!loaded && !ink && (isMarkdown(loaded.path) || compiled || svg)
  // Without room for both halves, a split shows the editor
  const shown: View = !hasPreview ? 'edit' : view === 'split' && !roomy ? 'edit' : view
  const marp = !!loaded && isMarkdown(loaded.path) && isMarp(preview)
  const deck: DeckSpec | null = other?.kind === 'pdf' && !other.tooLarge ? { project, path: other.path, kind: 'pdf', version }
    : compiled && build?.has_pdf ? { project, path: loaded!.path, kind: 'pdf', version: pdfVersion }
    : marp ? { project, path: loaded!.path, kind: 'marp', version }
    : null
  useEffect(() => {
    if (!moreOpen) return
    const onDown = (event: MouseEvent) => {
      if (moreRef.current && !moreRef.current.contains(event.target as Node)) setMoreOpen(false)
    }
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') setMoreOpen(false) }
    window.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey)
    }
  }, [moreOpen])

  const icon = 'rounded-lg p-1.5 text-muted hover:bg-surface hover:text-fg disabled:opacity-40'
  const pathParts = path ? path.split('/') : []
  const hasOverflow = !!path || deck?.kind === 'pdf' || (!!loaded && isInkNote(loaded.path))

  return <main className="flex min-h-0 min-w-0 flex-1 flex-col">
    <header className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
      <button onClick={() => setTreeOpen(!treeOpen)} disabled={path === null} aria-pressed={treeOpen} aria-label="ファイル一覧" title="ファイル一覧"
        className={`rounded-lg p-1.5 ${treeOpen ? 'bg-raised text-fg' : 'text-muted hover:text-fg'}`}><FolderTree className="size-5" aria-hidden /></button>
      <nav aria-label="パンくず" className={`flex min-w-0 items-center gap-1 overflow-x-auto text-xs text-muted ${width < 560 ? 'order-last basis-full' : 'flex-1 basis-0'}`}>
        {pathParts.length > 0 ? pathParts.map((part, idx) => {
          const isLast = idx === pathParts.length - 1
          const prefix = pathParts.slice(0, idx + 1).join('/')
          return (
            <span key={prefix} className="flex shrink-0 items-center gap-1">
              {idx > 0 && <ChevronRight className="size-3 opacity-50" aria-hidden />}
              {isLast ? (
                <span className="max-w-52 truncate font-medium text-fg" title={path ?? undefined}>
                  {part}{dirty && <span className="ml-1 text-warn" aria-label="未保存">●</span>}
                </span>
              ) : (
                <button type="button" onClick={() => { setFolder(prefix); setTreeOpen(true) }}
                  className="max-w-32 truncate rounded px-1 py-0.5 hover:bg-surface hover:text-fg">
                  {part}
                </button>
              )}
            </span>
          )
        }) : null}
      </nav>
      {width < 560 && <span className="flex-1" />}
      {loaded && !ink && (
        <button onClick={askAiAboutEditor} className="flex items-center gap-1 rounded-lg border border-accent/50 px-2 py-1.5 text-xs text-accent hover:bg-accent/10"
          aria-label="AIに聞く" title="AIに聞く">
          <Sparkles className="size-3.5" aria-hidden />{width >= 560 && <span>AIに聞く</span>}
        </button>
      )}
      {deck && <button aria-label="発表" onClick={() => setPresenting(deck)} title={dirty ? '保存済みの内容で発表します' : '発表'}
        className="flex items-center gap-1 rounded-lg border border-border px-2 py-1.5 text-sm text-muted hover:text-fg">
        <Presentation className="size-4" aria-hidden />{width >= 560 && <span>発表</span>}
      </button>}
      {hasPreview && <div className="flex rounded-lg border border-border" role="group" aria-label="表示の切り替え">
        {([['edit', '編集', SquarePen], ['split', '分割', Columns2], ['preview', '表示', Eye]] as const).map(([value, label, Icon]) =>
          <button key={value} onClick={() => { setView(value); setTreeOver(false) }} aria-pressed={shown === value} aria-label={label} title={label}
            className={`p-1.5 ${value === 'split' && !roomy ? 'hidden' : ''} ${shown === value ? 'bg-raised text-fg' : 'text-muted hover:text-fg'}`}>
            <Icon className="size-4" aria-hidden />
          </button>)}
      </div>}
      {loaded && <button onClick={() => void save()} disabled={!editable || !dirty || saving}
        title={canEdit ? '保存（Ctrl+S / ⌘S）' : '編集は無効です'}
        className="flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 text-sm text-accent-fg disabled:opacity-40">
        <Save className="size-4" aria-hidden />{saving ? '保存中…' : '保存'}
      </button>}
      {hasOverflow && (
        <div ref={moreRef} className="relative">
          <button type="button" onClick={() => setMoreOpen((v) => !v)} aria-expanded={moreOpen} aria-label="その他のファイル操作" title="その他の操作"
            className={`rounded-lg border border-border p-1.5 ${moreOpen ? 'bg-raised text-fg' : 'text-muted hover:text-fg'}`}>
            <MoreHorizontal className="size-4" aria-hidden />
          </button>
          {moreOpen && (
            <div className="absolute right-0 top-full z-30 mt-1.5 min-w-48 rounded-xl border border-border bg-bg p-1 text-xs shadow-xl">
              {path && (
                <a href={api.downloadUrl(project, path)} download={path.split('/').pop()} onClick={() => setMoreOpen(false)}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-surface">
                  <Download className="size-3.5 text-muted" aria-hidden />ファイルをダウンロード
                </a>
              )}
              {deck?.kind === 'pdf' && (
                <a href={api.pdfUrl(deck.project, deck.path, deck.version)} download={deck.path.split('/').pop()!.replace(/\.(typ|tex)$/i, '.pdf')}
                  onClick={() => setMoreOpen(false)}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-surface">
                  <Download className="size-3.5 text-muted" aria-hidden />PDFを保存
                </a>
              )}
              {loaded && isInkNote(loaded.path) && (
                <button type="button" onClick={() => { setMoreOpen(false); setRawInk((v) => !v) }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-surface">
                  <SquarePen className="size-3.5 text-muted" aria-hidden />{rawInk ? '手書き表示に戻す' : 'SVGソースを編集'}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </header>

    {!canEdit && <p className="border-b border-border bg-surface px-3 py-1.5 text-xs text-muted">
      閲覧のみです。編集するには .env の OMNI_ALLOW_FILE_EDIT=true と、設定画面の「ファイルの編集」が必要です。
    </p>}
    {problem && <p role="alert" className="flex items-start gap-3 border-b border-border px-3 py-2 text-sm text-danger">
      <span className="flex-1">{problem}</span><button onClick={() => setProblem(null)} className="text-muted">閉じる</button>
    </p>}
    {conflict && <div role="alert" className="flex flex-wrap items-center gap-2 border-b border-border bg-surface px-3 py-2 text-sm">
      <span className="flex-1">このファイルは読み込み後に変更されています（エージェントや別の画面による変更）。</span>
      <button onClick={() => { if (path && window.confirm('編集中の内容を破棄して読み込み直しますか？')) void load(project, path) }}
        className="rounded-lg border border-border px-2 py-1">読み込み直す</button>
      <button onClick={() => { if (window.confirm('ファイル側の変更を上書きして保存しますか？')) void save(true) }}
        className="rounded-lg border border-danger px-2 py-1 text-danger">上書き保存</button>
    </div>}

    <div className="flex min-h-0 flex-1">
      {treeOpen && <aside aria-label="ファイル一覧" style={widthVar('tree', tree.width)}
        onKeyDown={(event) => { if (event.key === 'Escape' && (checked.size || selecting)) { event.preventDefault(); uncheck() } }}
        className={`flex shrink-0 flex-col border-r border-border ${roomy ? 'w-[var(--tree-w)]' : besideFile ? 'w-[var(--tree-w)] max-w-[45%]' : 'w-full'}`}>
        <>
          <div className="flex border-b border-border text-[11px]" role="tablist" aria-label="サイドバーの切り替え">
            {([
              ['files', 'ファイル', FolderTree],
              ['outline', '目次', List],
            ] as const).map(([key, label, Icon]) => (
              <button key={key} role="tab" aria-selected={sideTab === key} onClick={() => setSideTab(key)}
                className={`flex flex-1 items-center justify-center gap-1 whitespace-nowrap border-b-2 px-1 py-2 ${sideTab === key ? 'border-accent text-accent' : 'border-transparent text-muted hover:text-fg'}`}>
                <Icon className="size-3.5 shrink-0" aria-hidden /><span>{label}</span>
              </button>
            ))}
          </div>

          {sideTab === 'outline' ? (
            <div className="scroll-stable min-h-0 flex-1 overflow-y-auto p-2 text-xs">
              {outline.length === 0 ? <p className="p-2 text-muted">見出し・シンボルはありません</p>
                : <ul className="space-y-0.5">
                  {outline.map((item, idx) => (
                    <li key={idx}>
                      <button onClick={() => { setJump({ line: item.line, tick: Date.now() }); if (view === 'preview') setView('edit') }}
                        style={{ paddingLeft: `${(item.level - 1) * 10 + 6}px` }}
                        className="flex w-full items-center justify-between gap-2 rounded py-1 pr-2 text-left hover:bg-raised">
                        <span className="truncate">{item.label}</span>
                        <span className="shrink-0 font-mono text-[10px] text-muted">:{item.line}</span>
                      </button>
                    </li>
                  ))}
                </ul>}
            </div>
          ) : <>
            {canEdit && <div className="flex flex-wrap items-center gap-0.5 border-b border-border px-1.5 py-1">
                <input ref={uploadInput} type="file" multiple hidden onChange={(e) => { if (e.target.files?.length) void uploadFiles(e.target.files); e.target.value = '' }} />
                <button onClick={() => setForm({ kind: 'file', value: folder ? `${folder}/` : folderOf(path ?? '') })} className={icon} aria-label="新しいファイル" title="新しいファイル"><FilePlus className="size-4" aria-hidden /></button>
                <button onClick={() => void createInkNote()} className={icon} aria-label="新しい手書きノート" title="新しい手書きノート（.ink.svg）"><PenTool className="size-4" aria-hidden /></button>
                <button onClick={(event) => {
                  setTypstMenu(below(event.currentTarget))
                  if (typstTemplates === null) {
                    api.blueprints().then((data) => setTypstTemplates(data.typst)).catch(() => setTypstTemplates([]))
                  }
                }} className={icon} aria-label="Typst テンプレートから作成" title="Blueprints Typst テンプレートから作成"><Sparkles className="size-4" aria-hidden /></button>
                <button onClick={() => setForm({ kind: 'folder', value: folder ? `${folder}/` : folderOf(path ?? '') })} className={icon} aria-label="新しいフォルダ" title="新しいフォルダ"><FolderPlus className="size-4" aria-hidden /></button>
                <button onClick={() => uploadInput.current?.click()} disabled={uploading} className={icon} aria-label="ファイルをアップロード" title="ファイルをアップロード"><Upload className="size-4" aria-hidden /></button>
                <button onClick={(event) => setMenu({ entry: current[0], at: below(event.currentTarget) })} disabled={!folder && !path} className={`${icon} ml-auto`} aria-haspopup="menu"
                  aria-label={folder ? '選択中のフォルダの操作' : '選択中のファイルの操作'} title={folder ?? path ?? undefined}><MoreHorizontal className="size-4" aria-hidden /></button>
            </div>}
            <div className="space-y-1.5 border-b border-border p-2">
              <div className="-my-0.5 flex items-center">
              <label className="mr-auto flex items-center gap-2 text-xs text-muted" title=". で始まるファイル・フォルダ">
                <input type="checkbox" checked={showHidden} onChange={(event) => { setShowHidden(event.target.checked); remember({ showHidden: event.target.checked }) }} />
                ドットファイルを表示
              </label>
              <button onClick={() => { if (selecting || checked.size) uncheck(); else setSelecting(true) }} aria-pressed={selecting || checked.size > 0} aria-label="選択" title="選択"
                className={`${icon} ${selecting || checked.size ? 'bg-raised text-fg' : ''}`}><ListChecks className="size-4" aria-hidden /></button>
              <button onClick={() => closeFolders(project)} className={icon} aria-label="すべて折りたたむ" title="すべて折りたたむ"><ChevronsDownUp className="size-4" aria-hidden /></button>
              <button onClick={refreshFiles} className={icon} aria-label="ファイル一覧を更新" title="ファイル一覧を更新"><RefreshCw className="size-4" aria-hidden /></button>
              </div>
              <input type="search" aria-label="ノートを検索" placeholder="ファイル名・本文・ノートを検索" value={query}
                onChange={(event) => setQuery(event.target.value)} className="w-full rounded border border-border bg-bg px-2 py-1 text-xs" />
              {indexError && <p role="alert" className="text-xs text-danger">{indexError}</p>}
              {noteIndex.truncated && <p className="text-xs text-muted">索引の上限に達しました。一部のノートは対象外です。</p>}
              {query.trim() && <ul aria-label="検索結果" className="max-h-48 overflow-auto text-xs">
                {searchResults.map((item) => <li key={`n:${item.path}`}><button className="w-full rounded p-1 text-left hover:bg-raised" onClick={(event) => choose(item.path, event.ctrlKey || event.metaKey)}>
                  <span className="block text-accent">{item.path}</span><span className="block truncate text-muted">{item.snippet}</span>
                </button></li>)}
                {codeSearch?.files.filter((p) => !searchResults.some((n) => n.path === p)).map((p) => (
                  <li key={`f:${p}`}><button onClick={() => open(p)} className="block w-full truncate rounded p-1 text-left text-accent hover:bg-raised">{p}</button></li>
                ))}
                {codeSearch?.matches.map((m, idx) => (
                  <li key={`m:${idx}`}><button onClick={() => open(m.path, '', m.line)} className="block w-full rounded p-1 text-left hover:bg-raised">
                    <span className="block truncate text-accent">{m.path}:{m.line}</span>
                    <span className="block truncate font-mono text-[11px] text-muted">{m.snippet}</span>
                  </button></li>
                ))}
                {!searchResults.length && !codeSearch?.files.length && !codeSearch?.matches.length && <li className="text-muted">一致するファイル・ノートがありません</li>}
              </ul>}
              {path && backlinks.length > 0 && <details open><summary className="cursor-pointer text-xs text-muted">バックリンク（{backlinks.length}）</summary>
                <ul aria-label="バックリンク" className="max-h-32 overflow-auto text-xs">{backlinks.map((item) => <li key={item.path}>
                  <button className="truncate text-accent" onClick={() => open(item.path)}>{item.path}</button>
                </li>)}</ul>
              </details>}
            </div>
            {form && <form onSubmit={(event) => { event.preventDefault(); void submitForm() }} className="flex flex-col gap-1.5 border-b border-border p-2">
              <label className="text-xs text-muted" htmlFor="docs-path">
{FORM[form.kind].label}
              </label>
              <input id="docs-path" autoFocus value={form.value} onChange={(event) => setForm({ ...form, value: event.target.value })}
                placeholder={form.kind === 'move' ? '（一番上）' : undefined} list={form.kind === 'move' ? `folders-${project}` : undefined}
                className="rounded-lg border border-border bg-bg px-2 py-1 text-sm" />
              {form.kind === 'move' && <datalist id={`folders-${project}`}>{folderNames.map((name) => <option key={name} value={name} />)}</datalist>}
              <div className="flex justify-end gap-2 text-sm">
                <button type="button" onClick={() => setForm(null)} className="px-2 py-1 text-muted">やめる</button>
                <button type="submit" className="rounded-lg bg-accent px-3 py-1 text-accent-fg">{FORM[form.kind].button}</button>
              </div>
            </form>}
            {(selecting || checked.size > 0) && <div role="toolbar" aria-label="選択した項目の操作" className="flex items-center gap-0.5 border-b border-border bg-accent/5 px-2 py-1 text-xs">
              <span role="status" className="mr-auto whitespace-nowrap">{checked.size}件を選択</span>
              <button onClick={() => { openTabs(selected); uncheck() }} disabled={!selected.some((item) => !item.folder)} className={icon} aria-label="選択したファイルを新しいタブで開く" title="新しいタブで開く"><ExternalLink className="size-4" aria-hidden /></button>
              {canEdit && <button onClick={() => setForm({ kind: 'move', value: '', from: selected })} disabled={!checked.size} className={icon} aria-label="選択した項目を移動" title="移動"><FolderInput className="size-4" aria-hidden /></button>}
              {canEdit && <button onClick={() => void remove(selected)} disabled={!checked.size} className={icon} aria-label="選択した項目を削除" title="削除"><Trash2 className="size-4" aria-hidden /></button>}
              <button onClick={uncheck} className={icon} aria-label="選択をやめる" title="選択をやめる"><X className="size-4" aria-hidden /></button>
            </div>}
            <div ref={list} className="scroll-stable min-h-0 flex-1 overflow-y-auto py-1"
              onDragOver={(event) => { if (canEdit && (event.dataTransfer.types.includes(FILE_DRAG) || event.dataTransfer.types.includes('Files'))) event.preventDefault() }}
              onDrop={(event) => { if (canEdit) { event.preventDefault(); dropped(event.dataTransfer, '') } }}>
              <Tree project={project} path="" depth={0} version={listVersion} selected={folder ?? path} onSelect={choose} onFolder={setFolder} showHidden={showHidden}
                checked={checked} checking={selecting || checked.size > 0} onCheck={check} onMenu={(entry, at) => setMenu({ entry, at })} onDrop={canEdit ? dropped : null} />
            </div>
          </>}
        </>
      </aside>}

      {treeOpen && besideFile && <Resizer label="ファイル一覧の幅" edge="right" width={tree.width} limits={TREE} others={sideWidth}
        onChange={tree.setWidth} onReset={tree.reset} />}
      <div className={`min-h-0 min-w-0 flex-1 ${treeOpen && !besideFile ? 'hidden' : 'flex'}`}>
        {path && loading && !loaded && <p className="p-4 text-sm text-muted">読み込み中…</p>}
        {other && (other.kind === 'image' && !other.tooLarge
          ? <Suspense fallback={<p className="p-4 text-sm text-muted">読み込み中…</p>}><ImageView src={api.imageUrl(project, other.path, version)} name={other.path} /></Suspense>
          : other.kind === 'pdf' && !other.tooLarge
          ? <Suspense fallback={<p className="p-4 text-sm text-muted">読み込み中…</p>}>
              <PdfView url={api.pdfUrl(project, other.path, version)} project={project} path={other.path} canEdit={canEdit}
                initialPage={pdfJump} onAskAi={(p) => void askAiAboutPdfPage(p)} />
            </Suspense>
          : <p className="p-4 text-sm text-muted">{other.kind === 'image' ? '画像は32 MiBまで表示できます' : other.kind === 'pdf' ? 'PDFは64 MiBまで表示できます' : 'この形式は表示・編集できません'}</p>)}
        {loaded && ink && (
          <Suspense fallback={<p className="p-4 text-sm text-muted">手書きノートを読み込み中…</p>}>
            <InkNote docKey={`${project}:${loaded.path}:${loaded.serial}`} text={loaded.text} readOnly={!editable} onChange={changed} onAskAi={askAiAboutInk} />
          </Suspense>
        )}
        {loaded && !ink && <>
          <div className={`min-h-0 min-w-0 flex-1 flex-col ${shown === 'preview' ? 'hidden' : 'flex'}`}>
            {loaded.truncated && <p className="border-b border-border px-3 py-1.5 text-xs text-muted">2 MiBを超えるため先頭だけを表示しています。このファイルは編集できません。</p>}
            <Suspense fallback={<p className="p-4 text-sm text-muted">エディタを読み込み中…</p>}>
              <Editor docKey={`${project}:${loaded.path}:${loaded.serial}`} path={loaded.path} text={loaded.text}
                readOnly={!editable} jump={jump} notePaths={noteIndex.notes.filter(listed).map((note) => note.path)}
                onChange={changed} onSave={() => void save()} onSelectionChange={setSelection} />
            </Suspense>
          </div>
          {hasPreview && shown === 'split' && <Resizer label="プレビューの幅" edge="left" width={previewSize.width} limits={PREVIEW}
            others={sideWidth + (treeOpen ? tree.width : 0)} onChange={previewSize.setWidth} onReset={previewSize.reset} />}
          {hasPreview && <div aria-label="プレビュー" tabIndex={0} style={widthVar('preview', previewSize.width)}
            className={`scroll-stable min-h-0 min-w-0 flex-1 flex-col overflow-y-auto border-border ${roomy && shown === 'split' ? 'border-l' : ''} ${compiled ? 'bg-surface' : svg ? '' : 'p-4'} ${shown === 'edit' ? 'hidden' : shown === 'split' ? 'flex w-[var(--preview-w)] flex-none' : 'flex'}`}>
            {svg ? <Suspense fallback={<p className="p-4 text-sm text-muted">読み込み中…</p>}>
              <ImageView src={loaded.truncated ? api.imageUrl(project, loaded.path, version) : svgUrl ?? ''} name={loaded.path} vector openable={loaded.truncated} />
            </Suspense> : compiled ? <>
              <div className="sticky top-0 z-10 border-b border-border bg-bg text-sm">
                <div className="flex items-center gap-2 px-3 py-1.5">
                  <span role="status" className={`min-w-0 flex-1 truncate ${build && !build.ok ? 'text-danger' : 'text-muted'}`}>
                    {building ? 'コンパイル中…' : buildError ? buildError : !build ? '' : build.ok ? `コンパイル成功（${build.seconds}秒）`
                      : `コンパイル失敗${build.has_pdf ? '（前回成功したPDFを表示中）' : ''}`}
                    {dirty && !building && '　未保存の変更は含まれません'}
                  </span>
                  {build && <button onClick={() => setLogOpen((value) => !value)} aria-expanded={logOpen} className="shrink-0 rounded-lg border border-border px-2 py-0.5 text-xs">ログ</button>}
                  <button onClick={() => void compile(project, loaded.path)} disabled={building} className="flex shrink-0 items-center gap-1 rounded-lg border border-border px-2 py-0.5 text-xs disabled:opacity-40">
                    <Play className="size-3" aria-hidden />再コンパイル
                  </button>
                </div>
                {build && build.diagnostics.length > 0 && <ul className="max-h-40 overflow-y-auto border-t border-border">
                  {build.diagnostics.map((item, index) => {
                    const here = item.path === loaded.path && item.line !== null
                    return <li key={index}>
                      <button disabled={!here} onClick={() => { setJump({ line: item.line!, tick: Date.now() }); if (view === 'preview') setView('edit') }}
                        className={`flex w-full gap-2 px-3 py-1 text-left text-xs ${here ? 'hover:bg-raised' : ''}`}>
                        <span className={`shrink-0 ${item.severity === 'error' ? 'text-danger' : 'text-warn'}`}>{item.severity === 'error' ? 'エラー' : '警告'}</span>
                        <span className="shrink-0 font-mono text-muted">{item.path && item.path !== loaded.path ? `${item.path}:` : ''}{item.line ?? ''}</span>
                        <span className="min-w-0 break-words">{item.message}</span>
                      </button>
                    </li>
                  })}
                </ul>}
                {logOpen && build && <pre className="max-h-60 overflow-auto border-t border-border p-2 font-mono text-[11px] leading-4">{build.log || '（出力なし）'}</pre>}
              </div>
              {build?.has_pdf && <Suspense fallback={<p className="p-4 text-sm text-muted">読み込み中…</p>}>
                <PdfView url={api.pdfUrl(project, loaded.path, pdfVersion)} />
              </Suspense>}
            </> : marp ? <Suspense fallback={<p className="p-4 text-sm text-muted">読み込み中…</p>}><MarpPreview text={preview} project={project} path={loaded.path} /></Suspense>
            : <div className="mx-auto w-full max-w-3xl">
              <NoteMarkdown text={preview} project={project} path={loaded.path} index={noteIndex} version={version}
                onOpen={open} onSearch={(value) => { setQuery(value); setTreeOpen(true) }} />
            </div>}
          </div>}
        </>}
      </div>
    </div>
    {typstMenu && (
      <Menu at={typstMenu} onClose={() => setTypstMenu(null)} label="Typst テンプレート">
        {typstTemplates === null ? (
          <div className="px-3 py-1.5 text-xs text-muted">読み込み中…</div>
        ) : typstTemplates.length === 0 ? (
          <div className="px-3 py-1.5 text-xs text-muted">Typst テンプレートが見つかりません</div>
        ) : typstTemplates.map((tpl) => (
          <MenuItem key={tpl.id} icon={FilePlus} label={tpl.name} onClick={() => void createFromTypstTemplate(tpl)} />
        ))}
      </Menu>
    )}
    {menu && (() => {
      const { entry } = menu
      const many = checked.has(entry.path) && checked.size > 1
      const run = (action: () => void) => () => { setMenu(null); action() }
      return <Menu at={menu.at} label={many ? `${checked.size}件の操作` : `${shortName(entry.path)} の操作`} onClose={() => setMenu(null)}>
        {many ? <MenuItem icon={ExternalLink} label="新しいタブで開く" disabled={!selected.some((item) => !item.folder)} onClick={run(() => { openTabs(selected); uncheck() })} />
          : entry.folder ? canEdit && <>
            <MenuItem icon={FilePlus} label="この中に新しいファイル" onClick={run(() => { setFolderOpen(project, entry.path, true); setForm({ kind: 'file', value: `${entry.path}/` }) })} />
            <MenuItem icon={FolderPlus} label="この中に新しいフォルダ" onClick={run(() => { setFolderOpen(project, entry.path, true); setForm({ kind: 'folder', value: `${entry.path}/` }) })} />
          </> : <>
            <MenuItem icon={ArrowRight} label="開く" onClick={run(() => open(entry.path))} />
            <MenuItem icon={ExternalLink} label="新しいタブで開く" onClick={run(() => choose(entry.path, true))} />
            <MenuItem icon={Columns2} label="横に並べて開く" onClick={run(() => { shell.open({ kind: 'file', project, ref: entry.path }, 'beside') })} />
          </>}
        {!many && <MenuItem icon={CheckSquare} label={checked.has(entry.path) ? '選択を外す' : '選択'} onClick={run(() => check(entry, false))} />}
        {(canEdit || (!many && !entry.folder)) && <MenuLine />}
        {canEdit && <MenuItem icon={FolderInput} label="移動…" onClick={run(() => setForm({ kind: 'move', value: '', from: many ? selected : [entry] }))} />}
        {canEdit && !many && <MenuItem icon={Pencil} label="改名…" onClick={run(() => rename(entry))} />}
        {canEdit && !many && !entry.folder && <MenuItem icon={CopyPlus} label="複製…" onClick={run(() => duplicate(entry))} />}
        {!many && !entry.folder && <MenuItem icon={Download} label="ダウンロード" onClick={run(() => {
          const link = document.createElement('a')
          link.href = api.downloadUrl(project, entry.path); link.download = shortName(entry.path); link.click()
        })} />}
        {canEdit && <><MenuLine /><MenuItem icon={Trash2} danger label="削除…" onClick={run(() => void remove(many ? selected : [entry]))} /></>}
      </Menu>
    })()}
    {presenting && createPortal(<Suspense fallback={null}><Presenter spec={presenting} onClose={() => setPresenting(null)} /></Suspense>, document.body)}
  </main>
}
