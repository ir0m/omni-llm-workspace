/** The record of a workflow's turns and checks: what is saved, plus what arrives while it runs. */
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type WorkflowCheck, type WorkflowEntry, type WorkflowRun, type WorkflowTurn } from './api'
import { applyUpdate, mergeUsage, type Update } from './blocks'

const FLUSH = 80
type Event = { name: string; data: Record<string, unknown> }
export const OUTPUT_EVENTS = ['turn', 'turn_update', 'turn_decisions', 'turn_finished', 'loop']

const sameCheck = (a: WorkflowCheck, b: WorkflowCheck) => a.step_seq === b.step_seq && a.task === b.task && a.attempt === b.attempt

function take(entries: WorkflowEntry[], { name, data }: Event): WorkflowEntry[] {
  if (name === 'loop') {
    if (data.kind !== 'verify_finished') return entries
    const check = { ...data, type: 'check' } as unknown as WorkflowCheck
    return entries.some((item) => item.type === 'check' && sameCheck(item, check)) ? entries : [...entries, check]
  }
  const at = entries.findIndex((item) => item.type === 'turn' && item.id === data.id)
  const known = entries[at] as WorkflowTurn | undefined
  // A stream that starts over tells about finished turns again: the saved record is complete
  if (known && known.status !== 'running') return entries
  if (name === 'turn') return known ? entries.map((item, index) => index === at ? data as unknown as WorkflowTurn : item) : [...entries, data as unknown as WorkflowTurn]
  if (!known) return entries
  let next = known
  if (name === 'turn_update') {
    const update = data.update as Update
    next = update.sessionUpdate === 'usage_update' ? { ...known, usage: mergeUsage(known.usage, update) } : { ...known, blocks: applyUpdate(known.blocks, update) }
  } else next = { ...known, ...data } as WorkflowTurn
  return entries.map((item, index) => index === at ? next : item)
}

export function useWorkflowOutput(run: WorkflowRun, visible: boolean) {
  const [entries, setEntries] = useState<WorkflowEntry[] | null>(null)
  const [failed, setFailed] = useState(false)
  const queue = useRef<Event[]>([])
  const timer = useRef<number | undefined>(undefined)

  const receive = useCallback((name: string, data: Record<string, unknown>) => {
    queue.current.push({ name, data })
    timer.current ??= window.setTimeout(() => {
      timer.current = undefined
      const events = queue.current
      queue.current = []
      setEntries((current) => events.reduce(take, current ?? []))
    }, FLUSH)
  }, [])
  useEffect(() => () => { window.clearTimeout(timer.current); timer.current = undefined; queue.current = [] }, [])

  useEffect(() => {
    if (!visible) return
    let current = true
    api.workflowOutput(run.id).then(({ entries: saved }) => {
      if (!current) return
      setFailed(false)
      setEntries((now) => {
        // Running turns come from the stream, which tells them from their start
        const done = saved.filter((item) => item.type === 'check' || item.status !== 'running')
        const has = (item: WorkflowEntry) => done.some((other) => item.type === 'turn' ? other.type === 'turn' && other.id === item.id : other.type === 'check' && sameCheck(other, item))
        return [...done, ...(now ?? []).filter((item) => !has(item))]
      })
    }).catch(() => { if (current) setFailed(true) })
    return () => { current = false }
  }, [run.id, run.status, run.step_seq, visible])

  return { entries, failed, receive }
}
