/** What a graph may do by itself: the agent's operations, and the points where it would wait for the user. */
import type { AppConfig, ApprovalMode, GateId, GraphNode, WorkflowPermissions } from '../api'

const LEVELS: { id: ApprovalMode; label: string; about: string }[] = [
  { id: 'ask', label: 'すべて確認', about: '編集もコマンドも、そのつど確認' },
  { id: 'auto_edit', label: '編集は自動', about: 'プロジェクト内の編集は自動、コマンドは確認' },
  { id: 'auto', label: '全自動', about: '編集もコマンドも確認なし' },
]
const CONDITION: Record<string, string> = {
  plan_gate: '計画ができたら、すぐ実装へ進む', finish_gate: 'レビューに合格したときだけ。それ以外は止まる',
}
const FANOUT = 'すべて成功し、変更の重なりがないときだけ。それ以外は止まる'

export function permissionSummary(value: WorkflowPermissions, gates: GraphNode[]): string {
  return [`操作: ${LEVELS.find((item) => item.id === value.approval_mode)?.label}`,
    ...gates.map((gate) => `${gate.label}: ${value.auto_approve.includes(gate.id as GateId) ? '自動' : '自分で'}`)].join(' · ')
}

export default function GraphPermissions({ value, gates, fanout, config, width, busy, onChange }: {
  value: WorkflowPermissions; gates: GraphNode[]; fanout: boolean; config: AppConfig | null; width: number; busy?: boolean
  onChange: (value: WorkflowPermissions) => void
}) {
  const most = LEVELS.findIndex((item) => item.id === (config?.approval_max ?? 'auto'))
  return <fieldset disabled={busy} className="space-y-4 disabled:opacity-60">
    <div>
      <p className="mb-1.5 text-xs text-muted">エージェントの操作</p>
      <div role="radiogroup" aria-label="エージェントの操作" className={`grid gap-2 ${width >= 560 ? 'grid-cols-3' : ''}`}>
        {LEVELS.map((item, index) => <button key={item.id} type="button" role="radio" aria-checked={item.id === value.approval_mode} disabled={index > most} onClick={() => onChange({ ...value, approval_mode: item.id })}
          className={`rounded-xl border p-3 text-left disabled:opacity-40 ${item.id === value.approval_mode ? 'border-accent bg-accent/5' : 'border-border hover:border-accent/60'}`}>
          <span className="block text-sm font-medium">{item.label}</span><span className="mt-0.5 block text-xs text-muted">{index > most ? '.env の上限を超えるため選べません' : item.about}</span></button>)}
      </div>
      {value.approval_mode === 'auto' && <p className="mt-1.5 text-xs text-warn">拒否リストのコマンドと、.env で禁止・確認にしたプロジェクト外の操作を除き、確認なしで実行します。</p>}
    </div>
    {gates.length > 0 && <div>
      <p className="mb-1.5 text-xs text-muted">自動で承認</p>
      <div className="space-y-2">{gates.map((gate) => <label key={gate.id} className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1" checked={value.auto_approve.includes(gate.id as GateId)}
          onChange={(event) => onChange({ ...value, auto_approve: event.target.checked ? [...value.auto_approve, gate.id as GateId] : value.auto_approve.filter((id) => id !== gate.id) })} />
        <span>{gate.label}<span className="block text-xs text-muted">{fanout ? FANOUT : CONDITION[gate.id]}</span></span></label>)}</div>
    </div>}
  </fieldset>
}
