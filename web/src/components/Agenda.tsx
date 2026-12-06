import { useCallback, useEffect, useRef, useState } from 'react'
import { CalendarDays, Check, ChevronLeft, ChevronRight, ListTodo, Plus, Trash2, X } from 'lucide-react'
import { api, ApiError, type AgendaEntry } from '../api'
import { useBackClose } from '../backClose'
import { useHorizontalSwipe } from '../swipe'

const deviceZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone

function newId() {
  // getRandomValues is also available on a LAN connection without HTTPS.
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}

function message(error: unknown) {
  return error instanceof ApiError ? error.message : 'サーバーに接続できません。通信を確認してもう一度試してください'
}

function dateKey(value: Date): string {
  return [value.getFullYear(), String(value.getMonth() + 1).padStart(2, '0'), String(value.getDate()).padStart(2, '0')].join('-')
}

function shiftDay(day: string, delta: number): string {
  const date = new Date(day + 'T12:00:00')
  date.setDate(date.getDate() + delta)
  return dateKey(date)
}

function displayDay(item: AgendaEntry): string {
  return item.starts_at === null ? item.day : dateKey(new Date(item.starts_at))
}

function displayTime(item: AgendaEntry): string {
  if (item.starts_at === null) return '終日'
  const date = new Date(item.starts_at)
  return [date.getHours(), date.getMinutes()].map(n => String(n).padStart(2, '0')).join(':')
}

const field = 'min-w-0 w-full rounded-lg border border-border bg-bg px-3 py-2.5'
const button = 'inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg border border-border px-3 text-sm hover:bg-surface'
const primary = 'inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg bg-accent px-3 text-sm font-medium text-accent-fg'

function EntryEditor({ initial, current, onSave, onDelete, onClose }: {
  initial: AgendaEntry
  current?: AgendaEntry
  onSave: (entry: AgendaEntry) => Promise<void>
  onDelete: (entry: AgendaEntry) => Promise<void>
  onClose: () => void
}) {
  const [draft, setDraft] = useState(initial)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [confirming, setConfirming] = useState(false)
  const remove = async () => {
    setSaving(true)
    setError('')
    try {
      await onDelete(draft)
    } catch (caught) {
      setError(message(caught))
      setConfirming(false)
    } finally {
      setSaving(false)
    }
  }
  const ref = useRef<HTMLDialogElement>(null)
  useBackClose(true, onClose)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  const isTask = draft.kind === 'task'
  const label = isTask ? 'ToDo' : '予定'
  return <dialog ref={ref} aria-label={label + 'の入力'} onCancel={(event) => { event.preventDefault(); onClose() }}
    className="ui-scale-in m-auto max-h-[90dvh] w-[min(26rem,94vw)] overflow-auto rounded-2xl border border-border bg-bg/95 p-5 text-fg shadow-2xl backdrop:bg-black/40 backdrop:backdrop-blur-xs">
    <form className="grid gap-4" onSubmit={async (event) => {
      event.preventDefault()
      if (saving || !draft.title.trim()) return
      setSaving(true)
      setError('')
      try {
        await onSave({ ...draft, title: draft.title.trim(), zone: draft.time ? draft.zone || deviceZone() : '' })
      } catch (caught) {
        setError(message(caught))
      } finally {
        setSaving(false)
      }
    }}>
      <header className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">{label}を{initial.revision ? '編集' : '追加'}</h2>
        <button type="button" className="rounded-lg p-2 text-muted" aria-label="閉じる" onClick={onClose}><X size={18} /></button>
      </header>
      <fieldset disabled={saving} className="grid min-w-0 gap-4">
      <label className="grid gap-1 text-sm">件名
        <input className={field} autoFocus required maxLength={200} value={draft.title}
          onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
      </label>
      <label className="grid gap-1 text-sm">{isTask ? '期限（任意）' : '日付'}
        <input className={field} type="date" required={!isTask} value={draft.day}
          onChange={(e) => setDraft({ ...draft, day: e.target.value })} />
      </label>
      {!isTask && <label className="grid gap-1 text-sm">開始時刻（空欄で終日）
        <input type="time" className={field} value={draft.time} onChange={(e) => setDraft({ ...draft, time: e.target.value })} />
      </label>}
      {draft.time && <p className="text-xs text-muted">入力時刻の地域　{draft.zone || deviceZone()}</p>}
      </fieldset>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {current && current.revision > draft.revision && draft.revision > 0 && <div className="grid gap-2 rounded-lg bg-surface p-3 text-sm">
        <p>保存済みの内容　{current.title} · {current.day || '期限なし'} {current.time} {current.zone}
          {isTask && (current.done ? ' · 完了' : ' · 未完了')}</p>
        <button type="button" disabled={saving} className={button} onClick={() => { setDraft(current); setError('') }}>保存済みの内容で編集し直す</button>
      </div>}
      {confirming ? <div role="group" aria-label="削除の確認" className="flex flex-wrap items-center justify-end gap-2">
        <span className="mr-auto text-sm">この{label}を削除しますか？</span>
        <button type="button" disabled={saving} className={button} onClick={() => setConfirming(false)}>やめる</button>
        <button type="button" disabled={saving} onClick={remove}
          className="inline-flex min-h-10 items-center rounded-lg bg-danger px-3 text-sm font-medium text-white disabled:opacity-40">{saving ? '削除中…' : '削除する'}</button>
      </div> : <div className="flex justify-end gap-2">
        {draft.revision > 0 && <button type="button" disabled={saving} onClick={() => setConfirming(true)}
          className="mr-auto inline-flex min-h-10 items-center gap-1.5 rounded-lg px-2 text-sm text-danger hover:bg-surface disabled:opacity-40">
          <Trash2 size={16} aria-hidden />削除
        </button>}
        <button type="button" className={button} onClick={onClose}>キャンセル</button>
        <button type="submit" disabled={saving || !draft.title.trim()} className={primary + ' disabled:opacity-40'}>{saving ? '保存中…' : initial.revision ? '更新' : '追加'}</button>
      </div>}
    </form>
  </dialog>
}

export default function Agenda({ onSignedOut, compact = false }: { onSignedOut: () => void; compact?: boolean }) {
  const [entries, setEntries] = useState<AgendaEntry[]>([])
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [taskError, setTaskError] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const signedOut = useRef(onSignedOut)
  signedOut.current = onSignedOut
  // Writes acknowledged so far, and what this screen deleted: a poll that started before a write may arrive after it
  const writes = useRef(0)
  const deleted = useRef(new Set<string>())

  const merge = useCallback((items: AgendaEntry[]) => setEntries(previous => {
    const byId = new Map(previous.map(item => [item.id, item]))
    for (const item of items) {
      if (!deleted.current.has(item.id) && (byId.get(item.id)?.revision ?? 0) < item.revision) byId.set(item.id, item)
    }
    return Array.from(byId.values())
  }), [])
  const refresh = useCallback(async () => {
    const before = writes.current
    try {
      const items = await api.agenda()
      // The server's list is the truth (deletions on other devices included) unless a write of ours overtook it
      if (writes.current === before) setEntries(items)
      else merge(items)
      setLoaded(true)
      setLoadError('')
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 401) signedOut.current()
      else setLoadError(message(caught))
    }
  }, [merge])
  const failed = async (caught: unknown) => {
    if (caught instanceof ApiError && caught.status === 401) signedOut.current()
    if (caught instanceof ApiError && caught.status === 409) await refresh()
  }
  useEffect(() => {
    const visible = () => { if (!document.hidden) void refresh() }
    visible()
    const timer = window.setInterval(visible, 15000)
    window.addEventListener('focus', visible)
    window.addEventListener('online', visible)
    document.addEventListener('visibilitychange', visible)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', visible)
      window.removeEventListener('online', visible)
      document.removeEventListener('visibilitychange', visible)
    }
  }, [refresh])
  async function save(entry: AgendaEntry) {
    const { kind, title, day, time, zone, done, revision } = entry
    try {
      const saved = await api.saveAgenda(entry.id, { kind, title, day, time, zone, done, revision })
      writes.current++
      merge([saved])
      return saved
    } catch (caught) {
      await failed(caught)
      throw caught
    }
  }
  async function remove(entry: AgendaEntry) {
    try {
      await api.deleteAgenda(entry.id, entry.revision)
    } catch (caught) {
      await failed(caught)
      throw caught
    }
    writes.current++
    deleted.current.add(entry.id)
    setEntries(previous => previous.filter(item => item.id !== entry.id))
  }
  const today = dateKey(new Date())
  const [pickedDay, pickDay] = useState<string | null>(null)
  const day = compact ? today : pickedDay ?? today
  const [view, setView] = useState<'day' | 'tasks'>('day')
  const [editing, setEditing] = useState<AgendaEntry | null>(null)
  const tasksOnly = !compact && view === 'tasks'
  const events = entries.filter(item => item.kind === 'event' && displayDay(item) === day)
    .sort((a, b) => (a.starts_at ?? -Infinity) - (b.starts_at ?? -Infinity))
  const tasks = entries.filter(item => item.kind === 'task' && (tasksOnly || item.day === day || (day === today && item.day && item.day < today && !item.done)))
    .filter(item => !compact || !item.done)
    .sort((a, b) => Number(a.done) - Number(b.done) || (a.day || '9999').localeCompare(b.day || '9999'))
  const create = (kind: AgendaEntry['kind']) => setEditing({ id: newId(), revision: 0, starts_at: null, zone: '', kind, title: '', day: tasksOnly ? '' : day, time: '', done: false })
  const monday = shiftDay(day, -((new Date(day + 'T12:00:00').getDay() + 6) % 7))
  const active = 'bg-accent text-accent-fg shadow-sm'
  const daySwipe = useHorizontalSwipe({
    enabled: !compact && !tasksOnly,
    onPrev: () => pickDay(shiftDay(day, -1)),
    onNext: () => pickDay(shiftDay(day, 1)),
  })
  return <section aria-label={compact ? '今日の予定とToDo' : '予定とToDo'} className={compact ? 'mb-6' : 'mx-auto w-full max-w-3xl px-5 py-8 md:px-8 md:py-14'}>
    {!compact && <>
      <header className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-3xl font-semibold">予定</h1>
        <div className="flex gap-1 rounded-xl bg-surface p-1 text-sm">
          {(['day', 'tasks'] as const).map(tab => <button key={tab} aria-pressed={view === tab} onClick={() => setView(tab)}
            className={`ui-pop min-h-9 rounded-lg px-3 ${tab === view ? 'bg-bg font-medium shadow-sm' : 'text-muted'}`}>{tab === 'day' ? '日別' : 'すべてのToDo'}</button>)}
        </div>
      </header>
      {!tasksOnly && <div {...daySwipe} className="mb-6 rounded-xl border border-border p-3">
        <div className="mb-3 flex items-center justify-between gap-2">
          <input type="date" aria-label="表示する日付" className="min-w-0 rounded-lg bg-surface px-2 py-1.5 font-medium" value={day}
            onChange={(e) => { if (e.target.value) pickDay(e.target.value) }} />
          <div className="flex items-center gap-1">
            <button aria-label="前の週" className="ui-pop rounded p-2 hover:bg-surface" onClick={() => pickDay(shiftDay(day, -7))}><ChevronLeft size={16} /></button>
            <button className="ui-pop rounded px-2 py-1.5 text-sm hover:bg-surface" onClick={() => pickDay(null)}>今日</button>
            <button aria-label="次の週" className="ui-pop rounded p-2 hover:bg-surface" onClick={() => pickDay(shiftDay(day, 7))}><ChevronRight size={16} /></button>
          </div>
        </div>
        <div className="grid grid-cols-7 gap-1">
          {Array.from('月火水木金土日', (weekday, index) => {
            const date = shiftDay(monday, index)
            const scheduled = entries.some(item => displayDay(item) === date && !item.done)
            return <button key={date} aria-label={date + (scheduled ? ' 登録あり' : '')} aria-pressed={date === day} onClick={() => pickDay(date)}
              className={`ui-pop flex flex-col items-center rounded-lg py-1.5 ${date === day ? active : 'hover:bg-surface'}`}>
              <span className="text-xs">{weekday}</span><span className="font-semibold tabular-nums">{Number(date.slice(-2))}</span>
              <span aria-hidden className={`mt-1 size-1 rounded-full ${scheduled ? 'bg-current' : 'bg-transparent'}`} />
            </button>
          })}
        </div>
      </div>}
    </>}
    {loadError && <div role="alert" className="mb-3 flex items-center gap-2 text-sm text-danger">{loadError}
      <button className={button} onClick={refresh}>再取得</button>
    </div>}
    {!loaded && !loadError && <p role="status" className="text-sm text-muted">予定を読み込み中…</p>}
    {loaded && <div className="grid gap-4">
      {!tasksOnly && <div>
        <div className="mb-1 flex items-center justify-between">
          <h2 className="flex items-center gap-2 font-semibold"><CalendarDays size={17} />{compact ? '今日の予定' : 'この日の予定'}</h2>
          <button aria-label="予定を追加" className="ui-pop flex min-h-10 items-center gap-1 rounded-lg px-2 text-sm text-accent hover:bg-surface" onClick={() => create('event')}><Plus size={16} />予定を追加</button>
        </div>
        <div className="divide-y divide-border rounded-xl border border-border">
          {!events.length && <p className="p-3 text-sm text-muted">予定はありません</p>}
          {events.map(item => <button key={item.id} onClick={() => setEditing(item)} className="flex w-full items-baseline gap-4 px-3 py-3 text-left transition-colors hover:bg-surface">
            <span className="w-12 shrink-0 text-sm font-medium tabular-nums text-accent">{displayTime(item)}</span><span className="min-w-0 break-words">{item.title}</span>
          </button>)}
        </div>
      </div>}
      <div>
        <div className="mb-1 flex items-center justify-between">
          <h2 className="flex items-center gap-2 font-semibold"><ListTodo size={17} />{tasksOnly ? 'すべてのToDo' : 'ToDo'}</h2>
          <button aria-label="ToDoを追加" className="ui-pop flex min-h-10 items-center gap-1 rounded-lg px-2 text-sm text-accent hover:bg-surface" onClick={() => create('task')}><Plus size={16} />ToDoを追加</button>
        </div>
        <div className="divide-y divide-border rounded-xl border border-border">
          {!tasks.length && <p className="p-3 text-sm text-muted">{tasksOnly ? 'ToDoはありません' : 'この日が期限のToDoはありません'}</p>}
          {tasks.map(item => <div key={item.id} className="flex items-center gap-1 px-1">
            <label className="relative grid size-10 shrink-0 cursor-pointer place-items-center">
              <input type="checkbox" className="peer size-5 appearance-none rounded-md border border-muted checked:border-accent checked:bg-accent"
                aria-label={item.title + 'の完了'} checked={item.done} disabled={busy !== null} onChange={async () => {
                  // Shown at once; put back if the server doesn't take it
                  const next = { ...item, done: !item.done }
                  const show = (shown: AgendaEntry) => setEntries(previous =>
                    previous.map(other => other.id === item.id && other.revision === item.revision ? shown : other))
                  setBusy(item.id)
                  setTaskError('')
                  show(next)
                  try { await save(next) }
                  catch (caught) { show(item); setTaskError(message(caught)) }
                  finally { setBusy(null) }
                }} />
              <Check size={14} className="pointer-events-none absolute hidden text-accent-fg peer-checked:block" />
            </label>
            <button className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-2 py-2.5 pr-2 text-left" onClick={() => setEditing(item)}>
              <span className={`min-w-0 break-words ${item.done ? 'text-muted line-through' : ''}`}>{item.title}</span>
              <span className="text-xs text-muted">{item.day && item.day < today && !item.done ? '期限超過 · ' : ''}{item.day || '期限なし'}</span>
            </button>
          </div>)}
        </div>
      </div>
      {taskError && <p role="alert" className="text-sm text-danger">{taskError}</p>}
    </div>}
    {editing && <EntryEditor initial={editing} current={entries.find(item => item.id === editing.id)} onClose={() => setEditing(null)} onSave={async item => {
      const saved = await save(item)
      if (!compact && saved.day) pickDay(displayDay(saved))
      if (!compact && !item.day) setView('tasks')
      setEditing(null)
    }} onDelete={async item => {
      await remove(item)
      setEditing(null)
    }} />}
  </section>
}
