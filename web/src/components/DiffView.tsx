/** A patch with its added and removed lines colored; with `notes`, its lines can be commented on. */
import { useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { MessageSquarePlus, X } from 'lucide-react'
import type { FileDiff } from '../api'
import { diffLines, sameLine, type DiffLine, type DiffNote, type Notes } from '../diffNotes'

const LOOK: Record<DiffLine['kind'], string> = { head: 'text-muted', hunk: 'bg-accent/10 text-accent', same: '', added: 'bg-ok/10 text-ok', removed: 'bg-danger/10 text-danger' }

export default function DiffView({ diff, notes }: { diff: FileDiff; notes?: Notes }) {
  const lines = useMemo(() => diff.patch ? diffLines(diff.patch) : [], [diff.patch])
  return <>
    {diff.truncated && <p className="p-3 text-xs text-muted">差分が大きいため先頭部分を表示しています</p>}
    {notes && lines.some((item) => item.line !== null) ? <Commented path={diff.path} lines={lines} notes={notes} />
      : <pre className="min-w-full w-max py-3 font-mono text-xs leading-5"><code>{lines.length ? lines.map((item, index) =>
        <span key={index} className={`block px-3 ${LOOK[item.kind]}`}>{item.text || '\u00a0'}</span>) : <span className="px-3 text-muted">差分はありません</span>}</code></pre>}
  </>
}

function Commented({ path, lines, notes }: { path: string; lines: DiffLine[]; notes: Notes }) {
  const [editing, setEditing] = useState<number | null>(null)
  const [at, setAt] = useState(() => lines.findIndex((item) => item.line !== null))
  const list = useRef<HTMLDivElement>(null)
  const focus = (index: number) => { setAt(index); list.current?.querySelector<HTMLElement>(`[data-line="${index}"]`)?.focus() }

  // One stop for the Tab key, the arrows go from line to line
  function onKey(event: KeyboardEvent, index: number) {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setEditing(index); return }
    const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0
    if (!step) return
    event.preventDefault()
    let next = index + step
    while (lines[next] && lines[next].line === null) next += step
    if (lines[next]) focus(next)
  }
  return <div ref={list} className="min-w-full w-max py-3 font-mono text-xs leading-5">{lines.map((item, index) => {
    if (item.line === null) return <div key={index} className={`whitespace-pre px-3 ${LOOK[item.kind]}`}>{item.text || '\u00a0'}</div>
    const here = { path, line: item.line, side: item.side }
    const note = notes.list.find((other) => sameLine(other, here))
    return <div key={index}>
      <div role="button" data-line={index} tabIndex={index === at ? 0 : -1} aria-label={`${item.line}行目${item.side === 'old' ? '（変更前）' : ''}にコメント: ${item.text}`}
        onFocus={() => setAt(index)} onKeyDown={(event) => onKey(event, index)}
        onClick={() => { if (!window.getSelection()?.toString()) setEditing(index) }}
        className={`group flex cursor-pointer whitespace-pre pr-3 outline-none hover:brightness-95 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent ${LOOK[item.kind]}`}>
        <span className="flex w-14 shrink-0 select-none items-center justify-end gap-1 pr-2 text-muted"><MessageSquarePlus className="size-3 opacity-30 group-hover:opacity-100 group-focus-visible:opacity-100" aria-hidden />{item.line}</span>
        <span>{item.text || '\u00a0'}</span></div>
      {editing === index ? <Editor note={note} onClose={() => { setEditing(null); focus(index) }} onSave={(text) => { notes.save({ ...here, code: item.text.slice(1), text }); setEditing(null); focus(index) }} />
        : note && <NoteCard note={note} onEdit={() => setEditing(index)} onRemove={() => notes.remove(note)} />}
    </div>
  })}</div>
}

function Editor({ note, onClose, onSave }: { note?: DiffNote; onClose: () => void; onSave: (text: string) => void }) {
  const [text, setText] = useState(note?.text ?? '')
  return <form className="sticky left-2 my-1 ml-2 w-80 rounded-lg border border-accent bg-bg p-2 font-sans" onSubmit={(event) => { event.preventDefault(); if (text.trim()) onSave(text.trim()) }}>
    <textarea autoFocus aria-label="この行へのコメント" rows={3} value={text} onChange={(event) => setText(event.target.value)}
      onKeyDown={(event) => { if (event.key === 'Escape' && !event.nativeEvent.isComposing) { event.preventDefault(); event.stopPropagation(); onClose() } }}
      className="w-full rounded-md border border-border bg-bg px-2 py-1.5 text-sm outline-none focus:border-accent" />
    <div className="mt-1 flex gap-2"><button disabled={!text.trim()} className="rounded-md bg-accent px-3 py-1 text-accent-fg disabled:opacity-40">{note ? '直す' : 'コメントを追加'}</button>
      <button type="button" onClick={onClose} className="px-2 py-1 text-muted hover:text-fg">やめる</button></div>
  </form>
}

function NoteCard({ note, onEdit, onRemove }: { note: DiffNote; onEdit: () => void; onRemove: () => void }) {
  return <div className="sticky left-2 my-1 ml-2 flex w-80 items-start gap-1 rounded-lg border border-warn/60 bg-bg p-2 font-sans">
    <button onClick={onEdit} className="min-w-0 flex-1 whitespace-pre-wrap break-words text-left text-sm">{note.text}</button>
    <button onClick={onRemove} aria-label={`${note.line}行目のコメントを消す`} className="shrink-0 p-1 text-muted hover:text-danger"><X className="size-3.5" aria-hidden /></button>
  </div>
}
