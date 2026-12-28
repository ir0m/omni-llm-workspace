/** Small pieces shared by the shell: a menu at a point of the screen, and how each kind of tab looks. */
import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { FolderTree, GitBranch, Layers, MessageSquare, Play, Search, SquareTerminal, Workflow, type LucideIcon } from 'lucide-react'
import type { Side, TabKind } from '../spaces'

export const KIND: Record<TabKind, { label: string; icon: LucideIcon }> = {
  start: { label: '新しいタブ', icon: Search },
  chat: { label: 'チャット', icon: MessageSquare },
  graph: { label: 'グラフ', icon: Workflow },
  mission: { label: 'ミッション', icon: Layers },
  file: { label: 'ファイル', icon: FolderTree },
  git: { label: '変更', icon: GitBranch },
  terminal: { label: '端末', icon: SquareTerminal },
  commands: { label: 'コマンド', icon: Play },
}

/** The places every project has, in the order they are offered. */
export function projectKinds(capabilities: string[] | undefined): TabKind[] {
  const has = (name: string) => !!capabilities?.includes(name)
  return ['chat', ...(has('workflows') ? ['graph' as const] : []), 'file', 'git',
    ...(has('terminal') ? ['terminal' as const] : []), ...(has('scripts') ? ['commands' as const] : [])]
}

export const shortName = (project: string) => project.split('/').pop()!

/** A copy of a project made for one job, as "app-wf-0123456789ab": its source's name, else null. */
export const copyOf = (project: string): string | null => project.match(/^(.+)-(?:wf|task)-[0-9a-f]{12}$/)?.[1] ?? null

/** The part of a pane a tab would take when it is dropped there. */
export const HALF: Record<Side, string> = { left: 'inset-y-0 left-0 w-1/2', right: 'inset-y-0 right-0 w-1/2', top: 'inset-x-0 top-0 h-1/2', bottom: 'inset-x-0 bottom-0 h-1/2', center: 'inset-0' }

/** Near an edge: that side. In the middle, or when no more panes fit: the pane itself. */
export function dropSide(event: React.DragEvent, full: boolean): Side {
  if (full) return 'center'
  const box = event.currentTarget.getBoundingClientRect()
  const [x, y] = [(event.clientX - box.left) / box.width, (event.clientY - box.top) / box.height]
  const nearest = ([['left', x], ['right', 1 - x], ['top', y], ['bottom', 1 - y]] as [Side, number][]).reduce((a, b) => b[1] < a[1] ? b : a)
  return nearest[1] < 0.28 ? nearest[0] : 'center'
}

export type Point = { x: number; y: number }

export const below = (element: HTMLElement): Point => {
  const rect = element.getBoundingClientRect()
  return { x: rect.left, y: rect.bottom + 4 }
}

export function Menu({ at, label, onClose, children }: { at: Point; label: string; onClose: () => void; children: React.ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  const [place, setPlace] = useState<Point>(at)
  useLayoutEffect(() => {
    const rect = box.current!.getBoundingClientRect()
    setPlace({ x: Math.max(8, Math.min(at.x, window.innerWidth - rect.width - 8)), y: Math.max(8, Math.min(at.y, window.innerHeight - rect.height - 8)) })
    const before = document.activeElement as HTMLElement | null
    box.current!.querySelector<HTMLElement>('button:not([disabled])')?.focus()
    return () => { if (document.activeElement === document.body) before?.focus?.() }
  }, [at.x, at.y])
  return createPortal(<>
    <div className="fixed inset-0 z-[80]" onClick={onClose} onContextMenu={(event) => { event.preventDefault(); onClose() }} aria-hidden />
    <div ref={box} role="menu" aria-label={label} style={{ left: place.x, top: place.y }}
      onKeyDown={(event) => {
        event.stopPropagation()
        if (event.key === 'Escape' || event.key === 'Tab') { event.preventDefault(); onClose(); return }
        if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
        event.preventDefault()
        const items = [...box.current!.querySelectorAll<HTMLElement>('button:not([disabled])')]
        const index = items.indexOf(document.activeElement as HTMLElement)
        items[(index + (event.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length]?.focus()
      }}
      className="fixed z-[81] max-h-[80dvh] min-w-52 max-w-72 overflow-y-auto rounded-xl border border-border bg-bg p-1 text-sm shadow-xl">
      {children}
    </div>
  </>, document.body)
}

export function MenuItem({ icon: Icon, label, hint, danger, disabled, onClick }: {
  icon?: React.ComponentType<{ className?: string }>; label: string; hint?: string; danger?: boolean; disabled?: boolean; onClick: () => void
}) {
  return <button role="menuitem" disabled={disabled} onClick={onClick}
    className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left outline-none hover:bg-raised focus-visible:bg-raised disabled:opacity-40 ${danger ? 'text-danger' : ''}`}>
    {Icon ? <Icon className="size-4 shrink-0" /> : <span className="size-4 shrink-0" />}
    <span className="min-w-0 flex-1 truncate">{label}</span>
    {hint && <kbd className="shrink-0 font-sans text-xs text-muted">{hint}</kbd>}
  </button>
}

export const MenuLine = () => <div className="my-1 border-t border-border" />
