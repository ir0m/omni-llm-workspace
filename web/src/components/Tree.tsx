/** The files of a project, folder by folder. */
import { useEffect, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, File, Folder, Link } from 'lucide-react'
import { api, type FileTree } from '../api'

const failure = (error: unknown) => error instanceof Error ? error.message : '読み込めませんでした'

type TreeProps = { project: string; path: string; depth: number; version: number; selected: string | null; onSelect: (path: string, newTab?: boolean) => void; showHidden?: boolean
  /** Called when a folder is clicked (it also opens or closes), so it can be renamed or deleted */
  onFolder?: (path: string) => void }

export default function Tree(props: TreeProps) {
  const { project, path, version, depth, selected, onSelect, onFolder, showHidden = true } = props
  const [tree, setTree] = useState<FileTree | null>(null)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const [error, setError] = useState<string | null>(null)
  const [more, setMore] = useState(false)
  const generation = useRef(0)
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
    {tree && <ul>
      {tree.entries.map((entry) => {
        const folder = entry.kind === 'directory'
        const open = expanded.has(entry.path)
        const unavailable = !folder && entry.kind !== 'file'
        return <li key={entry.path}>
          <button disabled={unavailable} aria-expanded={folder ? open : undefined}
            aria-label={entry.name} aria-current={selected === entry.path && (!folder || onFolder) ? 'true' : undefined}
            title={unavailable ? `${entry.name}（リンク・特殊ファイルは閲覧できません）` : entry.path}
            onAuxClick={(event) => { if (event.button === 1 && !folder) onSelect(entry.path, true) }}
            onClick={(event) => {
              if (!folder) { onSelect(entry.path, event.ctrlKey || event.metaKey); return }
              onFolder?.(entry.path)
              setExpanded((old) => {
                const next = new Set(old)
                if (next.has(entry.path)) next.delete(entry.path)
                else next.add(entry.path)
                return next
              })
            }}
            style={{ paddingLeft: 12 + Math.min(depth * 14, 98) }}
            className={`flex w-full items-center gap-1.5 py-1.5 pr-3 text-left text-sm disabled:opacity-45 ${selected === entry.path ? 'bg-raised' : 'hover:bg-raised/60'}`}>
            {folder ? open ? <ChevronDown className="size-3.5 shrink-0" /> : <ChevronRight className="size-3.5 shrink-0" /> : <span className="w-3.5 shrink-0" />}
            {folder ? <Folder className="size-4 shrink-0 text-muted" /> : entry.kind === 'link' ? <Link className="size-4 shrink-0 text-muted" /> : <File className="size-4 shrink-0 text-muted" />}
            <span className="truncate">{entry.name}</span>
          </button>
          {folder && open && <Tree {...props} path={entry.path} depth={depth + 1} />}
        </li>
      })}
      {tree.entries.length === 0 && <li className="px-3 py-2 text-sm text-muted">表示できるファイルはありません</li>}
    </ul>}
    {tree?.next_offset != null && <button onClick={loadMore} disabled={more} className="m-2 rounded-lg border border-border px-3 py-1 text-sm disabled:opacity-50">
      {more ? '読み込み中…' : 'さらに表示'}
    </button>}
  </>
}
