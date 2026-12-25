/** The steps of a workflow as a graph: left to right where there is room, top to bottom otherwise. */
import { Bot, Check, CircleAlert, Cog, LoaderCircle, RotateCcw, User } from 'lucide-react'
import type { GraphNode, WorkflowPreset } from '../api'

export type NodeState = 'todo' | 'running' | 'waiting' | 'done' | 'failed' | 'stopped'

const ROLE = { ai: { icon: Bot, label: 'AI' }, human: { icon: User, label: 'あなた' }, system: { icon: Cog, label: '自動' } }
const LOOK: Record<NodeState, string> = {
  todo: 'border-border bg-bg', running: 'border-accent bg-accent/10', waiting: 'border-warn bg-warn/10',
  done: 'border-ok/60 bg-bg', failed: 'border-danger bg-danger/10', stopped: 'border-warn border-dashed bg-bg',
}
export const NODE_STATE: Record<NodeState, string> = { todo: 'まだ', running: '実行中', waiting: '判断待ち', done: '完了', failed: '失敗', stopped: '中断' }

function Mark({ state }: { state: NodeState }) {
  if (state === 'running') return <LoaderCircle className="size-3.5 animate-spin text-accent" aria-hidden />
  if (state === 'done') return <Check className="size-3.5 text-ok" aria-hidden />
  if (state === 'waiting' || state === 'failed' || state === 'stopped') return <CircleAlert className={`size-3.5 ${state === 'failed' ? 'text-danger' : 'text-warn'}`} aria-hidden />
  return null
}

const H = 62
const NAME = { fontSize: 11, fill: 'currentColor', stroke: 'var(--color-surface)', strokeWidth: 5, paintOrder: 'stroke' }

export default function GraphCanvas({ graph, width, stateOf, note, selected, onSelect }: {
  graph: WorkflowPreset['graph']; width: number
  stateOf?: (node: GraphNode) => NodeState
  /** A short line under the name, as "試行 2" */
  note?: (node: GraphNode) => string | null
  selected?: string | null
  onSelect?: (id: string) => void
}) {
  const count = graph.nodes.length
  const index = new Map(graph.nodes.map((node, at) => [node.id, at]))
  const gap = count > 6 ? 26 : 30
  const across = width >= count * (count > 6 ? 96 : 112) + (count - 1) * gap + 4
  const nodeWidth = across ? Math.min(168, Math.floor((width - 4 - (count - 1) * gap) / count)) : Math.min(300, width - 110)
  const back = graph.edges.filter((edge) => index.get(edge.to)! <= index.get(edge.from)!)
  const deepest = Math.max(0, ...back.map((edge) => index.get(edge.from)! - index.get(edge.to)!))
  const at = (position: number) => across ? { x: 2 + position * (nodeWidth + gap), y: 16 } : { x: 2, y: 16 + position * (H + 26) }
  const total = across ? { width: 4 + count * nodeWidth + (count - 1) * gap, height: 16 + H + (deepest ? 26 + deepest * 24 : 8) }
    : { width: nodeWidth + (back.length ? 106 : 4), height: 20 + count * H + (count - 1) * 26 }

  return <div className="relative" style={total} role="group" aria-label="作業の流れ">
    <svg width={total.width} height={total.height} className="absolute inset-0 text-muted" aria-hidden>
      <defs><marker id="graph-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 8 4 0 8z" fill="currentColor" /></marker></defs>
      {/* The names of the ways back last: no line may cross them */}
      {[false, true].map((names) => graph.edges.map((edge) => {
        const [from, to] = [index.get(edge.from)!, index.get(edge.to)!]
        const [a, b] = [at(from), at(to)]
        const key = `${edge.from}-${edge.to}`
        if (to > from) return !names && <path key={key} fill="none" stroke="currentColor" strokeOpacity=".6" markerEnd="url(#graph-arrow)"
          d={across ? `M${a.x + nodeWidth} ${a.y + H / 2}H${b.x - 2}` : `M${a.x + 28} ${a.y + H}V${b.y - 2}`} />
        const span = from - to
        if (across) {
          const [x1, x2, y] = [a.x + nodeWidth * 0.4, b.x + nodeWidth * (span > 1 ? 0.45 : 0.65), a.y + H]
          const depth = 4 + span * 24
          return names ? <text key={key} {...NAME} x={(x1 + x2) / 2} y={y + depth + 13} textAnchor="middle">{edge.label}</text> : <path key={key} fill="none" stroke="currentColor" strokeOpacity=".6" strokeDasharray="4 3" markerEnd="url(#graph-arrow)"
            d={`M${x1} ${y}v${depth - 8}q0 8 -8 8H${x2 + 8}q-8 0 -8 -8V${y + 2}`} />
        }
        const [y1, y2, x] = [a.y + H * 0.4, b.y + H * (span > 1 ? 0.45 : 0.65), a.x + nodeWidth]
        const depth = 8 + span * 16
        return names ? <text key={key} {...NAME} x={x + depth + 5} y={span > 1 ? y1 - 14 : (y1 + y2) / 2 + 4}>{edge.label}</text> : <path key={key} fill="none" stroke="currentColor" strokeOpacity=".6" strokeDasharray="4 3" markerEnd="url(#graph-arrow)"
          d={`M${x} ${y1}h${depth - 8}q8 0 8 -8V${y2 + 8}q0 -8 -8 -8H${x + 2}`} />
      }))}
    </svg>
    {graph.nodes.map((node, position) => {
      const { icon: Icon, label } = ROLE[node.role]
      const state = stateOf?.(node) ?? 'todo'
      const place = at(position)
      const Box = onSelect ? 'button' : 'div'
      return <Box key={node.id} onClick={onSelect ? () => onSelect(node.id) : undefined} aria-pressed={onSelect ? selected === node.id : undefined}
        title={node.description} aria-label={`${node.label}${stateOf ? `: ${NODE_STATE[state]}` : ''}`} style={{ left: place.x, top: place.y, width: nodeWidth, height: H }}
        className={`absolute flex flex-col justify-center gap-1 rounded-xl border px-2.5 text-left ${LOOK[state]} ${selected === node.id ? 'ring-2 ring-accent/50' : ''}`}>
        <span className="flex items-center gap-1.5 text-[11px] text-muted"><Icon className="size-3.5 shrink-0" aria-hidden /><span className="truncate">{note?.(node) ?? label}</span>
          <span className="ml-auto flex shrink-0 items-center gap-1">{node.loop && <RotateCcw className="size-3" aria-label="通るまで繰り返す" />}<Mark state={state} /></span></span>
        <span className="truncate text-[13px] font-medium">{node.label}</span>
      </Box>
    })}
  </div>
}
