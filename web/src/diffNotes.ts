/** Comments on the lines of a diff, kept until they are sent back to the author of the change. */
import { useCallback, useRef, useState } from 'react'

export type Side = 'new' | 'old'
export type DiffLine = { text: string; kind: 'head' | 'hunk' | 'same' | 'added' | 'removed'; line: number | null; side: Side }
export type DiffNote = { path: string; line: number; side: Side; code: string; text: string }
export type Notes = { list: DiffNote[]; save: (note: DiffNote) => void; remove: (note: DiffNote) => void }
/** What the server takes as one comment */
export const COMMENT_LIMIT = 8000

export const sameLine = (a: Pick<DiffNote, 'path' | 'line' | 'side'>, b: Pick<DiffNote, 'path' | 'line' | 'side'>) => a.path === b.path && a.line === b.line && a.side === b.side
export const placeOf = (note: DiffNote) => `${note.path}:${note.line}${note.side === 'old' ? '（変更前）' : ''}`

/** The lines of a patch with their numbers. Inside a hunk its header says how many lines follow, so a removed "-- x" is no file header. */
export function diffLines(patch: string): DiffLine[] {
  let [before, after, left, right] = [0, 0, 0, 0]
  return patch.split('\n').map((text) => {
    const hunk = left <= 0 && right <= 0 ? /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(text) : null
    if (hunk) {
      [before, left, after, right] = [Number(hunk[1]), Number(hunk[2] ?? 1), Number(hunk[3]), Number(hunk[4] ?? 1)]
      return { text, kind: 'hunk', line: null, side: 'new' }
    }
    if ((left <= 0 && right <= 0) || text.startsWith('\\')) return { text, kind: 'head', line: null, side: 'new' }
    if (text.startsWith('+')) { right -= 1; return { text, kind: 'added', line: after++, side: 'new' } }
    if (text.startsWith('-')) { left -= 1; return { text, kind: 'removed', line: before++, side: 'old' } }
    left -= 1
    right -= 1
    before += 1
    return { text, kind: 'same', line: after++, side: 'new' }
  })
}

/** One text for the author: what was written as a whole, then each line with its comment */
export function compose(comment: string, notes: DiffNote[]): string {
  const lines = notes.map((note) => `- ${placeOf(note)}\n  > ${note.code.slice(0, 300)}\n  ${note.text.trim().replace(/\n/g, '\n  ')}`)
  return [comment.trim(), lines.length ? `差分へのコメント:\n${lines.join('\n')}` : ''].filter(Boolean).join('\n\n')
}

type Draft = { key: string; comment: string; notes: DiffNote[] }
const stored = (key: string) => `omni.graph.draft.${key}`
function read(key: string): Draft {
  try {
    const value = JSON.parse(sessionStorage.getItem(stored(key)) ?? '{}')
    return { key, comment: typeof value.comment === 'string' ? value.comment : '', notes: Array.isArray(value.notes) ? value.notes : [] }
  } catch { return { key, comment: '', notes: [] } }
}

/** What is written for one decision; it survives a reload and a failed send */
export function useDraft(key: string) {
  const current = useRef<Draft | null>(null)
  const [, redraw] = useState(0)
  if (current.current?.key !== key) current.current = read(key)
  const update = useCallback((change: (draft: Draft) => Partial<Draft>) => {
    const next = { ...current.current!, ...change(current.current!) }
    current.current = next
    try {
      if (next.comment || next.notes.length) sessionStorage.setItem(stored(next.key), JSON.stringify({ comment: next.comment, notes: next.notes }))
      else sessionStorage.removeItem(stored(next.key))
    } catch { /* storage disabled */ }
    redraw((value) => value + 1)
  }, [])
  const draft = current.current
  return {
    comment: draft.comment, notes: draft.notes,
    setComment: (comment: string) => update(() => ({ comment })),
    save: (note: DiffNote) => update(({ notes }) => ({ notes: notes.some((item) => sameLine(item, note)) ? notes.map((item) => sameLine(item, note) ? note : item) : [...notes, note] })),
    remove: (note: DiffNote) => update(({ notes }) => ({ notes: notes.filter((item) => !sameLine(item, note)) })),
    clear: () => update(() => ({ comment: '', notes: [] })),
  }
}
