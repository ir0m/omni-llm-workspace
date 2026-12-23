/** Which folders are open in the file tree of each project: shared by its tabs and kept in this browser. */
import { useSyncExternalStore } from 'react'

const KEY = 'omni.tree'
const MAX_PROJECTS = 40
const MAX_FOLDERS = 300
const NONE: ReadonlySet<string> = new Set()

const open = new Map<string, ReadonlySet<string>>()
const listeners = new Set<() => void>()

try {
  const saved: unknown = JSON.parse(localStorage.getItem(KEY) ?? '{}')
  for (const [project, folders] of Object.entries(saved && typeof saved === 'object' ? saved : {})) {
    if (Array.isArray(folders)) open.set(project, new Set(folders.filter((item) => typeof item === 'string')))
  }
} catch { /* storage disabled or damaged */ }

function put(project: string, folders: Iterable<string>) {
  open.delete(project) // the newest goes last
  open.set(project, new Set([...folders].slice(-MAX_FOLDERS)))
  for (const old of [...open.keys()].slice(0, Math.max(0, open.size - MAX_PROJECTS))) open.delete(old)
  try {
    localStorage.setItem(KEY, JSON.stringify(Object.fromEntries([...open].map(([name, set]) => [name, [...set]]))))
  } catch { /* storage disabled or full */ }
  for (const listener of listeners) listener()
}

const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener) } }
const get = (project: string) => open.get(project) ?? NONE

export const useOpenFolders = (project: string) => useSyncExternalStore(subscribe, () => get(project))

export function setFolderOpen(project: string, folder: string, value: boolean) {
  const now = get(project)
  if (now.has(folder) !== value) put(project, value ? [...now, folder] : [...now].filter((item) => item !== folder))
}

/** Open every folder above a file, so it can be seen in the tree. */
export function reveal(project: string, path: string) {
  const parts = path.split('/').slice(0, -1)
  const above = parts.map((_, index) => parts.slice(0, index + 1).join('/'))
  const now = get(project)
  if (above.some((folder) => !now.has(folder))) put(project, new Set([...now, ...above]))
}

export const closeFolders = (project: string) => { if (get(project).size) put(project, []) }

/** A folder got another path (or is gone, null): what was open in it follows. */
export function folderMoved(project: string, from: string, to: string | null) {
  const now = [...get(project)]
  const within = (path: string) => path === from || path.startsWith(`${from}/`)
  if (now.some(within)) put(project, now.flatMap((path) => !within(path) ? [path] : to === null ? [] : [to + path.slice(from.length)]))
}

// Every open file list of a project reads again after a change made in any of its tabs
const changes = new Map<string, number>()
export const useFilesVersion = (project: string) => useSyncExternalStore(subscribe, () => changes.get(project) ?? 0)
export function filesChanged(project: string) {
  changes.set(project, (changes.get(project) ?? 0) + 1)
  for (const listener of listeners) listener()
}
