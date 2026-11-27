import { useEffect, useRef, useState } from 'react'
import { CalendarDays, Check, ChevronLeft, ChevronRight, ListTodo, Plus, X } from 'lucide-react'
import { useBackClose } from '../backClose'

type Kind = 'event' | 'task'
type AgendaEntry = {
  id: string
  kind: Kind
  title: string
  day: string
  time: string
  done: boolean
}

export function useDraftAgenda() {
  const [entries, setEntries] = useState<AgendaEntry[]>([])
  const updateAgenda = (entry: AgendaEntry) => setEntries(current =>
    current.some(item => item.id === entry.id) ? current.map(item => item.id === entry.id ? entry : item) : [...current, entry])
  return { entries, updateAgenda }
}

function dateKey(value: Date): string {
  return [value.getFullYear(), String(value.getMonth() + 1).padStart(2, '0'), String(value.getDate()).padStart(2, '0')].join('-')
}

function shiftDay(day: string, delta: number): string {
  const date = new Date(day + 'T12:00:00')
  date.setDate(date.getDate() + delta)
  return dateKey(date)
}

// Draft IDs only live for this preview session.
let nextDraft = 1

const field = 'min-w-0 w-full rounded-lg border border-border bg-bg px-3 py-2.5'
const button = 'inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg border border-border px-3 text-sm hover:bg-surface'
const primary = 'inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg bg-accent px-3 text-sm font-medium text-accent-fg'

function EntryEditor({ initial, onSave, onClose }: {
  initial: AgendaEntry
  onSave: (entry: AgendaEntry) => void
  onClose: () => void
}) {
  const [draft, setDraft] = useState(initial)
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
    className="m-auto max-h-[90dvh] w-[min(26rem,94vw)] overflow-auto rounded-2xl border border-border bg-bg p-5 text-fg shadow-xl backdrop:bg-black/40">
    <form className="grid gap-4" onSubmit={(event) => {
      event.preventDefault()
      if (draft.title.trim()) onSave({ ...draft, time: isTask ? '' : draft.time, title: draft.title.trim() })
    }}>
      <header className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">{label}を{initial.id ? '編集' : '追加'}</h2>
        <button type="button" className="rounded-lg p-2 text-muted" aria-label="閉じる" onClick={onClose}><X size={18} /></button>
      </header>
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
      <p className="text-xs text-muted">試作中の入力は、この画面を再読み込みすると消えます。</p>
      <div className="flex justify-end gap-2">
        <button type="button" className={button} onClick={onClose}>キャンセル</button>
        <button type="submit" disabled={!draft.title.trim()} className={primary + ' disabled:opacity-40'}>{initial.id ? '更新' : '追加'}</button>
      </div>
    </form>
  </dialog>
}

export default function Agenda({ entries, onChange, compact = false }: {
  entries: AgendaEntry[]
  onChange: (entry: AgendaEntry) => void
  compact?: boolean
}) {
  const today = dateKey(new Date())
  const [pickedDay, pickDay] = useState<string | null>(null)
  const day = compact ? today : pickedDay ?? today
  const [view, setView] = useState<'day' | 'tasks'>('day')
  const [editing, setEditing] = useState<AgendaEntry | null>(null)
  const tasksOnly = !compact && view === 'tasks'
  const events = entries.filter(item => item.kind === 'event' && item.day === day)
    .sort((a, b) => a.time.localeCompare(b.time))
  const tasks = entries.filter(item => item.kind === 'task' && (tasksOnly || item.day === day || (day === today && item.day && item.day < today && !item.done)))
    .filter(item => !compact || !item.done)
    .sort((a, b) => Number(a.done) - Number(b.done) || (a.day || '9999').localeCompare(b.day || '9999'))
  const create = (kind: Kind) => setEditing({ id: '', kind, title: '', day: tasksOnly ? '' : day, time: '', done: false })
  const monday = shiftDay(day, -((new Date(day + 'T12:00:00').getDay() + 6) % 7))
  const active = 'bg-accent text-accent-fg'
  return <section aria-label={compact ? '今日の予定とToDo' : '予定とToDo'} className={compact ? 'mb-6' : 'mx-auto w-full max-w-3xl px-5 py-8 md:px-8 md:py-14'}>
    {!compact && <>
      <header className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-3xl font-semibold">予定</h1>
        <div className="flex gap-1 rounded-xl bg-surface p-1 text-sm">
          {(['day', 'tasks'] as const).map(tab => <button key={tab} aria-pressed={view === tab} onClick={() => setView(tab)}
            className={`min-h-9 rounded-lg px-3 ${tab === view ? 'bg-bg font-medium shadow-sm' : 'text-muted'}`}>{tab === 'day' ? '日別' : 'すべてのToDo'}</button>)}
        </div>
      </header>
      {!tasksOnly && <div className="mb-6 rounded-xl border border-border p-3">
        <div className="mb-3 flex items-center justify-between gap-2">
          <input type="date" aria-label="表示する日付" className="min-w-0 rounded-lg bg-surface px-2 py-1.5 font-medium" value={day}
            onChange={(e) => { if (e.target.value) pickDay(e.target.value) }} />
          <div className="flex items-center gap-1">
            <button aria-label="前の週" className="rounded p-2 hover:bg-surface" onClick={() => pickDay(shiftDay(day, -7))}><ChevronLeft size={16} /></button>
            <button className="rounded px-2 py-1.5 text-sm hover:bg-surface" onClick={() => pickDay(null)}>今日</button>
            <button aria-label="次の週" className="rounded p-2 hover:bg-surface" onClick={() => pickDay(shiftDay(day, 7))}><ChevronRight size={16} /></button>
          </div>
        </div>
        <div className="grid grid-cols-7 gap-1">
          {Array.from('月火水木金土日', (weekday, index) => {
            const date = shiftDay(monday, index)
            const scheduled = entries.some(item => item.day === date && !item.done)
            return <button key={date} aria-label={date + (scheduled ? ' 登録あり' : '')} aria-pressed={date === day} onClick={() => pickDay(date)}
              className={`flex flex-col items-center rounded-lg py-1.5 ${date === day ? active : 'hover:bg-surface'}`}>
              <span className="text-xs">{weekday}</span><span className="font-semibold tabular-nums">{Number(date.slice(-2))}</span>
              <span aria-hidden className={`mt-1 size-1 rounded-full ${scheduled ? 'bg-current' : 'bg-transparent'}`} />
            </button>
          })}
        </div>
      </div>}
    </>}
    <div className="grid gap-4">
      {!tasksOnly && <div>
        <div className="mb-1 flex items-center justify-between">
          <h2 className="flex items-center gap-2 font-semibold"><CalendarDays size={17} />{compact ? '今日の予定' : 'この日の予定'}</h2>
          <button aria-label="予定を追加" className="flex min-h-10 items-center gap-1 px-2 text-sm text-accent" onClick={() => create('event')}><Plus size={16} />予定を追加</button>
        </div>
        <div className="divide-y divide-border rounded-xl border border-border">
          {!events.length && <p className="p-3 text-sm text-muted">予定はありません</p>}
          {events.map(item => <button key={item.id} onClick={() => setEditing(item)} className="flex w-full items-baseline gap-4 px-3 py-3 text-left hover:bg-surface">
            <span className="w-12 shrink-0 text-sm font-medium tabular-nums text-accent">{item.time || '終日'}</span><span className="min-w-0 break-words">{item.title}</span>
          </button>)}
        </div>
      </div>}
      <div>
        <div className="mb-1 flex items-center justify-between">
          <h2 className="flex items-center gap-2 font-semibold"><ListTodo size={17} />{tasksOnly ? 'すべてのToDo' : 'ToDo'}</h2>
          <button aria-label="ToDoを追加" className="flex min-h-10 items-center gap-1 px-2 text-sm text-accent" onClick={() => create('task')}><Plus size={16} />ToDoを追加</button>
        </div>
        <div className="divide-y divide-border rounded-xl border border-border">
          {!tasks.length && <p className="p-3 text-sm text-muted">{tasksOnly ? 'ToDoはありません' : 'この日が期限のToDoはありません'}</p>}
          {tasks.map(item => <div key={item.id} className="flex items-center gap-1 px-1">
            <label className="relative grid size-10 shrink-0 cursor-pointer place-items-center">
              <input type="checkbox" className="peer size-5 appearance-none rounded-md border border-muted checked:border-accent checked:bg-accent"
                aria-label={item.title + 'の完了'} checked={item.done} onChange={() => onChange({ ...item, done: !item.done })} />
              <Check size={14} className="pointer-events-none absolute hidden text-accent-fg peer-checked:block" />
            </label>
            <button className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-2 py-2.5 pr-2 text-left" onClick={() => setEditing(item)}>
              <span className={`min-w-0 break-words ${item.done ? 'text-muted line-through' : ''}`}>{item.title}</span>
              <span className="text-xs text-muted">{item.day && item.day < today && !item.done ? '期限超過 · ' : ''}{item.day || '期限なし'}</span>
            </button>
          </div>)}
        </div>
      </div>
    </div>
    {editing && <EntryEditor initial={editing} onClose={() => setEditing(null)} onSave={item => {
      onChange({ ...item, id: item.id || String(nextDraft++) })
      if (!compact && item.day) pickDay(item.day)
      if (!compact && !item.day) setView('tasks')
      setEditing(null)
    }} />}
  </section>
}
