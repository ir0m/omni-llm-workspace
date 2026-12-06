/** Touch swipe gestures with strict guards so swiping never conflicts with drawing, code editing, or sliders. */
import { useRef, useState } from 'react'

export type SwipeHint = { direction: 'left' | 'right'; progress: number; label: string }

function hasHorizontalScroll(element: Element | null): boolean {
  let node = element
  while (node && node !== document.body) {
    if (node instanceof HTMLElement && node.scrollWidth > node.clientWidth + 4) {
      const overflow = window.getComputedStyle(node).overflowX
      if (overflow === 'auto' || overflow === 'scroll') return true
    }
    node = node.parentElement
  }
  return false
}

export function shouldIgnoreSwipe(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false
  if (target.closest('[data-swipe-ignore="true"], .cm-editor, .xterm, input, textarea, select, [contenteditable="true"]')) {
    return true
  }
  return hasHorizontalScroll(target)
}

export function useSwipeNavigation(options: {
  enabled: boolean
  leftLabel: string | null
  rightLabel: string | null
  onSwipeLeft: () => void
  onSwipeRight: () => void
  onEdgeLeft?: () => void
  onEdgeRight?: () => void
}) {
  const [hint, setHint] = useState<SwipeHint | null>(null)
  const gesture = useRef<{
    startX: number
    startY: number
    startAt: number
    edge: 'left' | 'right' | null
    locked: 'x' | 'y' | null
  } | null>(null)

  const onTouchStart = (event: React.TouchEvent) => {
    if (!options.enabled || event.touches.length !== 1) return
    const touch = event.touches[0]
    const edge: 'left' | 'right' | null =
      touch.clientX <= 24 ? 'left' : touch.clientX >= window.innerWidth - 24 ? 'right' : null
    if (!edge && shouldIgnoreSwipe(event.target)) return
    gesture.current = { startX: touch.clientX, startY: touch.clientY, startAt: Date.now(), edge, locked: null }
  }

  const onTouchMove = (event: React.TouchEvent) => {
    const state = gesture.current
    if (!state || event.touches.length !== 1) return
    const touch = event.touches[0]
    const dx = touch.clientX - state.startX
    const dy = touch.clientY - state.startY
    if (!state.locked) {
      if (Math.abs(dx) < 12 && Math.abs(dy) < 12) return
      state.locked = Math.abs(dx) > Math.abs(dy) * 1.6 ? 'x' : 'y'
    }
    if (state.locked !== 'x') return
    const progress = Math.min(1, Math.abs(dx) / 80)
    if (dx > 18) {
      const label = state.edge === 'left' && options.onEdgeLeft ? '一覧を開く' : options.leftLabel
      setHint(label ? { direction: 'right', progress, label } : null)
    } else if (dx < -18) {
      const label = state.edge === 'right' && options.onEdgeRight ? 'AI パネル' : options.rightLabel
      setHint(label ? { direction: 'left', progress, label } : null)
    } else {
      setHint(null)
    }
  }

  const onTouchEnd = (event: React.TouchEvent) => {
    const state = gesture.current
    gesture.current = null
    setHint(null)
    if (!state || state.locked !== 'x') return
    const touch = event.changedTouches[0]
    if (!touch) return
    const dx = touch.clientX - state.startX
    const dt = Math.max(1, Date.now() - state.startAt)
    const velocity = Math.abs(dx) / dt
    const triggered = Math.abs(dx) >= 64 || (Math.abs(dx) >= 40 && velocity >= 0.45)
    if (!triggered) return
    if (dx > 0) {
      if (state.edge === 'left' && options.onEdgeLeft) options.onEdgeLeft()
      else if (options.leftLabel) options.onSwipeRight()
    } else {
      if (state.edge === 'right' && options.onEdgeRight) options.onEdgeRight()
      else if (options.rightLabel) options.onSwipeLeft()
    }
  }

  const onTouchCancel = () => {
    gesture.current = null
    setHint(null)
  }

  return {
    hint,
    handlers: { onTouchStart, onTouchMove, onTouchEnd, onTouchCancel },
  }
}

/** Simple horizontal swipe helper for sub-views (PDF pages, Agenda days/weeks). */
export function useHorizontalSwipe(options: {
  enabled?: boolean
  onPrev: () => void
  onNext: () => void
}) {
  const start = useRef<{ x: number; y: number; at: number } | null>(null)
  return {
    onTouchStart: (event: React.TouchEvent) => {
      if (options.enabled === false || event.touches.length !== 1) return
      if (shouldIgnoreSwipe(event.target)) return
      const t = event.touches[0]
      start.current = { x: t.clientX, y: t.clientY, at: Date.now() }
    },
    onTouchEnd: (event: React.TouchEvent) => {
      const s = start.current
      start.current = null
      if (!s || options.enabled === false) return
      const t = event.changedTouches[0]
      if (!t) return
      const dx = t.clientX - s.x
      const dy = t.clientY - s.y
      const velocity = Math.abs(dx) / Math.max(1, Date.now() - s.at)
      if (Math.abs(dx) > Math.abs(dy) * 1.8 && (Math.abs(dx) >= 56 || (Math.abs(dx) >= 36 && velocity >= 0.45))) {
        event.stopPropagation()
        if (dx > 0) options.onPrev()
        else options.onNext()
      }
    },
  }
}
