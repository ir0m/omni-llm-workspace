/** The files of a project, folder by folder. Rows can be checked, dragged into folders and have a menu. */
import { useEffect, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, File, Folder, FolderOpen, Link } from 'lucide-react'
import { api, type FileTree } from '../api'
import { setFolderOpen, useOpenFolders } from '../treeState'
import type { Point } from './ui'

export const FILE_DRAG = 'application/x-omni-files'
export type Entry = { path: string; folder: boolean }

const failure = (error: unknown) => error instanceof Error ? error.message : '読み込めませんでした'

type TreeProps = {
  project: string; path: string; depth: number; version: number
  selected: string | null
  onSelect: (path: string, newTab?: boolean) => void
  showHidden?: boolean
  /** Called when a folder is clicked (it also opens or closes) */
  onFolder: (path: string) => void
  checked: ReadonlyMap<string, boolean>
  /** Check boxes are always shown, not only under the pointer */
  checking: boolean
  /** With `range`, everything between the last one and this one */
  onCheck: (entry: Entry, range: boolean) => void
  onMenu: (entry: Entry, at: Point) => void
  /** null: nothing can be moved */
  onDrop: ((data: DataTransfer, folder: string) => void) | null
}

export default function Tree(props: TreeProps) {
  const { project, path, version, depth, selected, onSelect, onFolder, showHidden = true, checked, checking, onCheck, onMenu, onDrop } = props
  const [tree, setTree] = useState<FileTree | null>(null)
  const expanded = useOpenFolders(project)
  const [error, setError] = useState<string | null>(null)
  const [more, setMore] = useState(false)
  const [over, setOver] = useState<string | null>(null)
  const generation = useRef(0)
  const list = useRef<HTMLUListElement>(null)
  useEffect(() => { setTree(null) }, [project, path, showHidden])
  useEffect(() => {
    const current = ++generation.current
    setError(null)
    setMore(false)
    api.files(project, path, 0, showHidden).then((data) => {
      if (current === generation.current) setTree(data)
    }).catch((reason) => {
      if (current === generation.current) setError(failure(reason))
    })
    return () => { generation.current++ }
  }, [project, path, version, showHidden])

  // The chosen row comes into view, also when its folder has just been read
  const here = !!tree?.entries.some((entry) => entry.path === selected)
  useEffect(() => {
    if (here) list.current?.querySelector(':scope > li > div[data-chosen]')?.scrollIntoView({ block: 'nearest' })
  }, [here, selected])

  async function loadMore() {
    if (tree?.next_offset == null || more) return
    const current = generation.current
    setMore(true)
    try {
      const next = await api.files(project, path, tree.next_offset, showHidden)
      if (current === generation.current) setTree({ ...next, entries: [...tree.entries, ...next.entries] })
    } catch (reason) {
      if (current === generation.current) setError(failure(reason))
    } finally {
      if (current === generation.current) setMore(false)
    }
  }

  return <>
    {error && <p role="alert" className="px-3 py-2 text-sm text-danger">{error}</p>}
    {!tree && !error && <p className="px-3 py-2 text-sm text-muted">読み込み中…</p>}
    {tree && <ul ref={list}>
      {tree.entries.map((entry) => {
        const folder = entry.kind === 'directory'
        const open = expanded.has(entry.path)
        const unavailable = !folder && entry.kind !== 'file'
        const item = { path: entry.path, folder }
        const marked = checked.has(entry.path)
        const chosen = selected === entry.path
        return <li key={entry.path}>
          <div data-chosen={chosen || undefined} draggable={!!onDrop && !unavailable}
            onDragStart={(event) => {
              const paths = marked ? [...checked].map(([at, isFolder]) => ({ path: at, folder: isFolder })) : [item]
              event.dataTransfer.setData(FILE_DRAG, JSON.stringify({ project, entries: paths }))
              event.dataTransfer.effectAllowed = 'move'
              event.stopPropagation()
            }}
            onDragOver={(event) => {
              if (!folder || !onDrop || !(event.dataTransfer.types.includes(FILE_DRAG) || event.dataTransfer.types.includes('Files'))) return
              event.preventDefault()
              event.stopPropagation()
              if (over !== entry.path) setOver(entry.path)
            }}
            onDragLeave={() => setOver(null)}
            onDrop={(event) => {
              setOver(null)
              if (!folder || !onDrop) return
              event.preventDefault()
              event.stopPropagation()
              onDrop(event.dataTransfer, entry.path)
            }}
            onContextMenu={(event) => { if (!unavailable) { event.preventDefault(); onMenu(item, { x: event.clientX, y: event.clientY }) } }}
            className={`group flex items-center pr-2 ${over === entry.path ? 'bg-accent/15 ring-1 ring-inset ring-accent' : marked ? 'bg-accent/10' : chosen ? 'bg-raised' : 'hover:bg-raised/60'}`}>
            <input type="checkbox" data-entry={entry.path} data-folder={folder || undefined} disabled={unavailable} checked={marked} aria-label={`${entry.name} を選択`} onChange={() => {}}
              onClick={(event) => onCheck(item, event.shiftKey)}
              className={`ml-2 size-3.5 shrink-0 accent-[var(--color-accent)] ${checking || marked ? '' : 'opacity-0 focus-visible:opacity-100 group-hover:opacity-100 pointer-coarse:hidden'}`} />
            <button disabled={unavailable} aria-expanded={folder ? open : undefined}
              aria-label={entry.name} aria-current={chosen ? 'true' : undefined}
              title={unavailable ? `${entry.name}（リンク・特殊ファイルは閲覧できません）` : entry.path}
              onAuxClick={(event) => { if (event.button === 1 && !folder) onSelect(entry.path, true) }}
              onClick={(event) => {
                if (event.shiftKey) { onCheck(item, true); return }
                if (!folder) { onSelect(entry.path, event.ctrlKey || event.metaKey); return }
                onFolder(entry.path)
                setFolderOpen(project, entry.path, !open)
              }}
              style={{ paddingLeft: 4 + Math.min(depth * 14, 98) }}
              className="flex min-w-0 flex-1 select-none items-center gap-1.5 py-1.5 text-left text-sm disabled:opacity-45">
              {folder ? open ? <ChevronDown className="size-3.5 shrink-0" /> : <ChevronRight className="size-3.5 shrink-0" /> : <span className="w-3.5 shrink-0" />}
              {folder ? open ? <FolderOpen className="size-4 shrink-0 text-muted" /> : <Folder className="size-4 shrink-0 text-muted" />
                : entry.kind === 'link' ? <Link className="size-4 shrink-0 text-muted" /> : <File className="size-4 shrink-0 text-muted" />}
              <span className="truncate">{entry.name}</span>
            </button>
          </div>
          {folder && open && <Tree {...props} path={entry.path} depth={depth + 1} />}
        </li>
      })}
      {tree.entries.length === 0 && <li className="px-3 py-1.5 text-xs text-muted" style={{ paddingLeft: 40 + Math.min(depth * 14, 98) }}>空のフォルダ</li>}
    </ul>}
    {tree?.next_offset != null && <button onClick={loadMore} disabled={more} className="m-2 rounded-lg border border-border px-3 py-1 text-sm disabled:opacity-50">
      {more ? '読み込み中…' : 'さらに表示'}
    </button>}
  </>
}
