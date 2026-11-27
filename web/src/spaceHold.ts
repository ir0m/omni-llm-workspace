/**
 * Hold Space in a text field to dictate; release it to stop. A short press still types a space.
 *
 * The browser and the IME handle the key as usual (a full-width space in Japanese input stays as the user set it,
 * and Space converts while the IME is composing, which never starts a hold). Only when the key is still down after
 * the delay does dictation start: the field goes back to its text from before the key went down, removing the
 * spaces the press and its repeats typed. While dictating, typing into the field is ignored.
 */
import { useCallback, useEffect, useRef, useState } from 'react'

const ENABLED = 'omni.spaceHold'
const DELAY = 'omni.spaceHoldMs'
export const HOLD_DELAY = { min: 200, max: 1000, step: 50, initial: 400 }

export type SpaceHoldSettings = { enabled: boolean; delay: number }

export function spaceHoldSettings(): SpaceHoldSettings {
  try {
    const delay = Number(localStorage.getItem(DELAY))
    return {
      enabled: localStorage.getItem(ENABLED) !== 'false',
      delay: Number.isFinite(delay) && delay >= HOLD_DELAY.min && delay <= HOLD_DELAY.max ? delay : HOLD_DELAY.initial,
    }
  } catch {
    return { enabled: true, delay: HOLD_DELAY.initial }
  }
}

export function saveSpaceHold(settings: SpaceHoldSettings) {
  try {
    localStorage.setItem(ENABLED, String(settings.enabled))
    localStorage.setItem(DELAY, String(settings.delay))
  } catch { /* storage disabled */ }
}

type Field = HTMLTextAreaElement | HTMLInputElement

export function useSpaceHold({ available, onRestore, onStart, onStop, onCancel }: {
  /** Dictation works here (a browser without it never starts a hold) */
  available: boolean
  /** Put the field's text back */
  onRestore: (text: string) => void
  /** Start dictating after this text */
  onStart: (text: string) => void
  onStop: () => void
  /** Drop what was dictated */
  onCancel: () => void
}) {
  const [recording, setRecording] = useState(false)
  const recordingRef = useRef(false)
  const held = useRef<{ timer: number; before: string } | null>(null)
  const latest = useRef({ onRestore, onStart, onStop, onCancel })
  latest.current = { onRestore, onStart, onStop, onCancel }

  const finish = useCallback((cancelled: boolean) => {
    const before = held.current?.before
    if (held.current) window.clearTimeout(held.current.timer)
    held.current = null
    if (!recordingRef.current) return
    recordingRef.current = false
    setRecording(false)
    if (cancelled) {
      latest.current.onCancel()
      if (before !== undefined) latest.current.onRestore(before)
    } else {
      latest.current.onStop()
    }
  }, [])

  const onKeyDown = useCallback((event: React.KeyboardEvent<Field>) => {
    if (recordingRef.current) {
      // Escape cancels the recording only, not a dialog around the field
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); finish(true) }
      else event.preventDefault()
      return
    }
    if (event.code !== 'Space') { finish(false); return }
    if (held.current || event.repeat || event.keyCode === 229) return  // a repeat before the delay types a space; removed if it becomes a hold
    const settings = spaceHoldSettings()
    if (!available || !settings.enabled || event.nativeEvent.isComposing
      || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    const before = event.currentTarget.value
    const timer = window.setTimeout(() => {
      if (!held.current) return
      recordingRef.current = true
      setRecording(true)
      latest.current.onRestore(before)
      latest.current.onStart(before)
    }, settings.delay)
    held.current = { timer, before }
  }, [available, finish])

  const onKeyUp = useCallback((event: React.KeyboardEvent<Field>) => {
    if (event.code !== 'Space') return
    if (recordingRef.current) event.preventDefault()
    if (recordingRef.current) finish(false)
    else if (held.current) { window.clearTimeout(held.current.timer); held.current = null }
  }, [finish])

  // Leaving the field (or the window) while holding: a key-up may never come
  const onBlur = useCallback(() => {
    if (recordingRef.current) finish(false)
    else if (held.current) { window.clearTimeout(held.current.timer); held.current = null }
  }, [finish])

  useEffect(() => {
    window.addEventListener('blur', onBlur)
    return () => {
      window.removeEventListener('blur', onBlur)
      if (held.current) window.clearTimeout(held.current.timer)
    }
  }, [onBlur])

  return { recording, onKeyDown, onKeyUp, onBlur, isRecording: () => recordingRef.current }
}
