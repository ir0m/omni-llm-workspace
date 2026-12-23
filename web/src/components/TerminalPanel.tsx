import { useCallback, useEffect, useRef, useState } from 'react'
import { Plus, X } from 'lucide-react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { api, projectPath, type TerminalSession } from '../api'

export default function TerminalPanel({ project }: { project: string }) {
  const host = useRef<HTMLDivElement>(null)
  const socket = useRef<WebSocket | null>(null)
  const terminal = useRef<Terminal | null>(null)
  const [enabled, setEnabled] = useState(false)
  const [sessions, setSessions] = useState<TerminalSession[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [status, setStatus] = useState('確認中…')

  const refresh = useCallback(async () => {
    try {
      const data = await api.terminals(project)
      setEnabled(data.enabled)
      setSessions(data.sessions)
      if (!data.enabled) {
        setStatus('端末は無効です。OMNI_ALLOW_TERMINAL=true の設定が必要です。')
        setActiveId(null)
      } else {
        setActiveId((current) => (current && data.sessions.some((s) => s.id === current) ? current : data.sessions[0]?.id ?? null))
        if (!data.sessions.length) setStatus('未接続（「新しいシェル」で開始）')
      }
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : '端末状態を確認できませんでした')
    }
  }, [project])

  useEffect(() => { void refresh() }, [refresh])

  async function addSession() {
    try {
      const created = await api.createTerminal(project)
      setSessions((prev) => [...prev, created])
      setActiveId(created.id)
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : 'シェルを開始できませんでした')
    }
  }

  async function killSession(id: string) {
    try {
      await api.deleteTerminal(project, id)
    } catch { /* ignore */ }
    setSessions((prev) => {
      const next = prev.filter((item) => item.id !== id)
      setActiveId((cur) => (cur === id ? next[0]?.id ?? null : cur))
      if (!next.length) setStatus('未接続（「新しいシェル」で開始）')
      return next
    })
  }

  useEffect(() => {
    if (!activeId || !host.current) return
    const term = new Terminal({ fontSize: 13, cursorBlink: true, scrollback: 3000, disableStdin: true, theme: { background: '#101014' } })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(host.current)
    terminal.current = term
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const ws = new WebSocket(`${proto}//${location.host}/api/projects/${projectPath(project)}/terminal/ws?session=${encodeURIComponent(activeId)}`)
    ws.binaryType = 'arraybuffer'
    socket.current = ws
    setStatus('接続中…')
    const resize = () => {
      if (!host.current?.clientWidth || !host.current?.clientHeight) return
      fit.fit()
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
    }
    ws.onopen = () => { term.options.disableStdin = false; setStatus('接続中（タブ切替しても維持）'); resize(); term.focus() }
    ws.onmessage = (event) => term.write(new Uint8Array(event.data))
    ws.onclose = (event) => {
      term.options.disableStdin = true
      setStatus(event.code === 1000 ? '切断されました（再選択で再接続できます）' : '終了または切断されました')
      socket.current = null
    }
    ws.onerror = () => setStatus('接続できません。ログイン状態と端末の許可を確認してください')
    const input = term.onData((data) => { if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'input', data })) })
    const observer = new ResizeObserver(resize)
    observer.observe(host.current)
    return () => {
      observer.disconnect(); input.dispose(); ws.onclose = null; ws.onerror = null; ws.onmessage = null; ws.onopen = null
      ws.close(); socket.current = null; terminal.current = null; term.dispose()
    }
  }, [activeId, project])

  function key(data: string) {
    if (socket.current?.readyState === WebSocket.OPEN) socket.current.send(JSON.stringify({ type: 'input', data }))
    terminal.current?.focus()
  }

  return <div className="flex min-h-0 flex-1 flex-col" onKeyDown={(e) => e.stopPropagation()}>
    <div className="flex flex-wrap items-center gap-1 border-b border-border px-2 py-1.5 text-xs">
      {sessions.map((item) => (
        <div key={item.id} className={`flex items-center rounded-lg border ${activeId === item.id ? 'border-accent bg-raised text-fg' : 'border-border text-muted'}`}>
          <button onClick={() => setActiveId(item.id)} className="px-2 py-1">{item.title}</button>
          <button onClick={() => void killSession(item.id)} aria-label={`${item.title} を終了`} title="シェルを終了" className="pr-1.5 text-muted hover:text-danger">
            <X className="size-3" />
          </button>
        </div>
      ))}
      <button disabled={!enabled} onClick={() => void addSession()}
        className="flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-muted hover:text-fg disabled:opacity-40">
        <Plus className="size-3.5" />新しいシェル
      </button>
      <span role="status" className="ml-auto truncate text-muted">{status}</span>
    </div>
    <p className="px-2 py-1 text-[11px] text-muted">永続セッション: タブを切り替えても実行を維持します。終了するときはタブの × を押してください。</p>
    <div className="relative min-h-0 flex-1 bg-[#101014]">
      <div ref={host} className="h-full overflow-hidden p-1" />
      {enabled && !sessions.length && <div className="absolute inset-0 flex items-center justify-center">
        <button onClick={() => void addSession()} className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-medium text-accent-fg">
          <Plus className="size-4" aria-hidden />シェルを始める</button></div>}
    </div>
    <div className="grid grid-cols-8 gap-1 p-2">
      {([['Ctrl+C', '\x03'], ['Ctrl+D', '\x04'], ['Esc', '\x1b'], ['Tab', '\t'], ['↑', '\x1b[A'], ['↓', '\x1b[B'], ['←', '\x1b[D'], ['→', '\x1b[C']] as const).map(([label, data]) =>
        <button key={label} onClick={() => key(data)} className="min-h-10 rounded border border-border px-1 py-2 text-xs">{label}</button>)}
    </div>
  </div>
}
