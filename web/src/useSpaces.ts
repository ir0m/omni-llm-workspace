/** The spaces of this user: shown from this browser at once, then kept in step with the server and other devices. */
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError } from './api'
import { initial, merge, normalize, readSpaces, type Layout, type Space, type State } from './spaces'

const KEY = 'omni.spaces'
const SAVE_AFTER = 600

/** `base` is what the server had at `revision`; the difference to the current spaces is what is still to be sent. */
type Sync = { revision: number; base: Space[] }

function remembered(): { state: State; sync: Sync } {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? 'null')
    const spaces = readSpaces(saved?.spaces)
    if (spaces.length) {
      const layouts: Record<string, Layout> = {}
      for (const [id, layout] of Object.entries(saved.layouts ?? {})) {
        if (validNode((layout as Layout)?.root)) layouts[id] = layout as Layout
      }
      return { state: normalize({ spaces, current: String(saved.current), layouts }),
        sync: { revision: Number(saved.revision) || 0, base: readSpaces(saved.base) } }
    }
  } catch { /* storage disabled, or data of another version */ }
  return { state: initial(), sync: { revision: 0, base: [] } }
}

function validNode(node: unknown): boolean {
  if (typeof node === 'string') return true
  const split = node as { dir?: unknown; ratio?: unknown; a?: unknown; b?: unknown } | null
  return !!split && (split.dir === 'row' || split.dir === 'col') && typeof split.ratio === 'number' && split.ratio > 0 && split.ratio < 1
    && validNode(split.a) && validNode(split.b)
}

const same = (a: Space[], b: Space[]) => JSON.stringify(a) === JSON.stringify(b)

export function useSpaces({ protectedTabs, onError }: {
  /** Tabs with unsaved edits: another device can't close them or move them away */
  protectedTabs: () => Set<string>
  onError: (error: unknown) => void
}) {
  const [start] = useState(remembered)
  const [state, setState] = useState(start.state)
  // The newest state, also between renders: the address bar and the next action read it at once
  const latest = useRef(start.state)
  const sync = useRef(start.sync)
  const timer = useRef<number | undefined>(undefined)
  const busy = useRef(false)
  const callbacks = useRef({ protectedTabs, onError })
  callbacks.current = { protectedTabs, onError }

  const remember = useCallback(() => {
    try { localStorage.setItem(KEY, JSON.stringify({ ...latest.current, ...sync.current })) } catch { /* storage disabled or full */ }
  }, [])

  const adopt = useCallback((revision: number, theirs: Space[]) => {
    const guarded = callbacks.current.protectedTabs()
    const base = sync.current.base.map((space) => ({ ...space, tabs: space.tabs.filter((tab) => !guarded.has(tab.id)) }))
    const spaces = sync.current.revision === 0 && !sync.current.base.length
      ? theirs  // a new browser takes the user's spaces instead of adding its empty one
      : merge(base, latest.current.spaces, theirs)
    sync.current = { revision, base: theirs }
    latest.current = normalize({ ...latest.current, spaces })
    setState(latest.current)
    remember()
  }, [remember])

  /** Get what other devices changed, and send what changed here. */
  const synchronize = useCallback(async () => {
    if (busy.current) return
    busy.current = true
    try {
      const server = await api.spaces()
      if (server.revision !== sync.current.revision && server.spaces.length) adopt(server.revision, readSpaces(server.spaces))
      else if (server.revision < sync.current.revision) sync.current = { revision: server.revision, base: [] }  // the server's data was reset
      for (let attempt = 0; attempt < 3 && !same(latest.current.spaces, sync.current.base); attempt += 1) {
        const sent = latest.current.spaces
        try {
          const { revision } = await api.saveSpaces(sync.current.revision, sent)
          sync.current = { revision, base: sent }
          remember()
        } catch (error) {
          if (!(error instanceof ApiError) || error.status !== 409) throw error
          const newer = await api.spaces()
          adopt(newer.revision, readSpaces(newer.spaces))
        }
      }
    } catch (error) {
      // Offline or an older server: this browser's copy still works, and the next change or focus tries again
      if (error instanceof ApiError && (error.status === 401 || error.status === 422)) callbacks.current.onError(error)
    } finally {
      busy.current = false
    }
  }, [adopt, remember])

  const change = useCallback((next: State) => {
    if (next === latest.current) return
    const moved = next.spaces !== latest.current.spaces
    latest.current = next
    setState(next)
    remember()
    if (!moved) return
    window.clearTimeout(timer.current)
    const later = () => {
      if (busy.current) timer.current = window.setTimeout(later, SAVE_AFTER)
      else void synchronize()
    }
    timer.current = window.setTimeout(later, SAVE_AFTER)
  }, [remember, synchronize])

  useEffect(() => {
    void synchronize()
    const focus = () => { if (!document.hidden) void synchronize() }
    window.addEventListener('focus', focus)
    document.addEventListener('visibilitychange', focus)
    return () => {
      window.clearTimeout(timer.current)
      window.removeEventListener('focus', focus)
      document.removeEventListener('visibilitychange', focus)
    }
  }, [synchronize])

  return { state, latest, change }
}
