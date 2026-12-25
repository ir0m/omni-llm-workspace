/** Browser notifications for approvals and finished replies, shown only while the tab is hidden.
 * They need HTTPS (Tailscale Serve) or localhost; elsewhere they quietly do nothing. */

const supported = () => typeof window !== 'undefined' && 'Notification' in window && window.isSecureContext

export function askToNotify() {
  if (supported() && Notification.permission === 'default') Notification.requestPermission().catch(() => undefined)
}

export const canNotify = () => supported() && Notification.permission === 'granted'

/** `tag`: a later notification with the same one takes its place, also from another window of the app */
export function notify(title: string, body: string, tag = 'omni-llm-workspace', onClick?: () => void) {
  if (!canNotify() || !document.hidden) return
  try {
    const shown = new Notification(title, { body, tag })
    if (onClick) shown.onclick = () => { window.focus(); shown.close(); onClick() }
  } catch {
    /* some mobile browsers only allow notifications from a service worker */
  }
}
