/** On a phone, everything around the message box can be folded away. The choice is kept per device and shared by all chats. */
import { useSyncExternalStore } from 'react'

const KEY = 'omni.composerFolded'
const narrow = window.matchMedia('(max-width: 767.98px)')
const listeners = new Set<() => void>()

function read(): boolean {
  try { return localStorage.getItem(KEY) === 'true' } catch { return false }
}

let folded = read()

function subscribe(listener: () => void) {
  listeners.add(listener)
  narrow.addEventListener('change', listener)
  return () => {
    listeners.delete(listener)
    narrow.removeEventListener('change', listener)
  }
}

function setFolded(value: boolean) {
  folded = value
  try { localStorage.setItem(KEY, String(value)) } catch { /* storage disabled: lasts until the page is reloaded */ }
  listeners.forEach((listener) => listener())
}

export function useComposerFold() {
  return {
    phone: useSyncExternalStore(subscribe, () => narrow.matches),
    folded: useSyncExternalStore(subscribe, () => folded && narrow.matches),
    setFolded,
  }
}
