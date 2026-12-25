/** What a graph may do by itself: the agent's operations, and the points where it would wait for the user. */
import { useState } from 'react'
import { Plus, X } from 'lucide-react'
import type { AllowRule, AppConfig, ApprovalMode, GateId, GraphNode, WorkflowPermissions } from '../api'

const LEVELS: { id: ApprovalMode; label: string; about: string }[] = [
  { id: 'ask', label: 'すべて確認', about: '編集もコマンドも、そのつど確認' },
  { id: 'auto_edit', label: '編集は自動', about: 'プロジェクト内の編集は自動、コマンドは確認' },
  { id: 'auto', label: '全自動', about: '編集もコマンドも確認なし' },
]
const CONDITION: Record<string, string> = {
  plan_gate: '計画ができたら、すぐ実装へ進む', finish_gate: '実地確認（使う場合）とレビューに合格したときだけ。それ以外は止まる',
}
const FANOUT = 'すべて成功し、変更の重なりがないときだけ。それ以外は止まる'

const SHELL_CONTROL = /[;&|`<>\n]|\$\(/
const KIND: Record<string, string> = { edit: '編集', delete: '削除', move: '移動', read: '読み取り', search: '検索', fetch: 'Web の取得' }
const ruleText = (rule: AllowRule) => rule.kind === 'execute' ? `${rule.prefix} …` : rule.kind === 'mcp' ? rule.tool ?? 'MCP' : `${KIND[rule.kind] ?? rule.kind}${rule.outside ? '（プロジェクト外も）' : ''}`

type Answer = '自動' | '確認' | '拒否'
/** What happens to each kind of operation, as omniws/agents/policy.py decides it. */
function table(level: ApprovalMode, config: AppConfig | null): { what: string; answer: Answer; note?: string }[] {
  const auto = level === 'auto'
  const outside = (limit?: string): Answer => limit === 'deny' ? '拒否' : limit === 'ask' || !auto ? '確認' : '自動'
  return [
    { what: 'ファイルを読む', answer: '自動' },
    { what: 'ファイルの編集・削除', answer: level === 'ask' ? '確認' : '自動', note: auto ? undefined : '.env・鍵・.git は、いつも確認' },
    { what: 'コマンドの実行', answer: config && !config.allow_shell ? '拒否' : auto ? '自動' : '確認', note: auto ? undefined : 'ls など読むだけのコマンドは、確認なしのことがあります' },
    { what: 'プロジェクトの外を読む', answer: outside(config?.outside_read) },
    { what: 'プロジェクトの外の変更・実行', answer: outside(config?.outside_write) },
  ]
}
const TONE: Record<Answer, string> = { 自動: 'text-ok', 確認: 'text-warn', 拒否: 'text-danger' }

function Rules({ rules, disabled, onChange }: { rules: AllowRule[]; disabled: boolean; onChange: (rules: AllowRule[]) => void }) {
  const [text, setText] = useState('')
  const prefix = text.trim().split(/\s+/).join(' ')
  const bad = SHELL_CONTROL.test(text)
  const add = () => {
    if (!prefix || bad || disabled) return
    if (!rules.some((rule) => rule.kind === 'execute' && rule.prefix === prefix)) onChange([...rules, { kind: 'execute', prefix }])
    setText('')
  }
  return <div>
    <p className="mb-1.5 text-xs text-muted">確認なしで許可するもの</p>
    {rules.length > 0 && <ul aria-label="確認なしで許可するもの" className="mb-2 flex flex-wrap gap-1.5">{rules.map((rule) => <li key={JSON.stringify(rule)} className="flex max-w-full items-center rounded-lg border border-border bg-bg pl-2.5 text-xs">
      <span className="min-w-0 break-all font-mono">{ruleText(rule)}</span>
      <button type="button" aria-label={`${ruleText(rule)} の許可を消す`} onClick={() => onChange(rules.filter((item) => item !== rule))} className="ml-1 shrink-0 rounded-lg p-1.5 text-muted hover:text-danger"><X className="size-3.5" aria-hidden /></button></li>)}</ul>}
    <div className="flex gap-2"><input aria-label="許可するコマンドの先頭" value={text} onChange={(event) => setText(event.target.value)} placeholder="npm test" maxLength={200}
      onKeyDown={(event) => { if (event.key === 'Enter' && !event.nativeEvent.isComposing) { event.preventDefault(); add() } }}
      className="min-w-0 flex-1 rounded-lg border border-border bg-bg px-2.5 py-1.5 font-mono text-[13px] outline-none focus:border-accent" />
      <button type="button" disabled={!prefix || bad} onClick={add} className="flex shrink-0 items-center gap-1 rounded-lg border border-border px-2.5 text-xs disabled:opacity-40"><Plus className="size-3.5" aria-hidden />許可に追加</button></div>
    {bad && <p className="mt-1 text-xs text-danger">; &amp; | &gt; &lt; ` $( を含むコマンドは登録できません</p>}
  </div>
}

export function permissionSummary(value: WorkflowPermissions, gates: GraphNode[]): string {
  return [`操作: ${LEVELS.find((item) => item.id === value.approval_mode)?.label}`,
    ...gates.map((gate) => `${gate.label}: ${value.auto_approve.includes(gate.id as GateId) ? '自動' : '自分で'}`),
    ...(value.allow_rules.length ? [`確認なしの許可 ${value.allow_rules.length}件`] : [])].join(' · ')
}

export default function GraphPermissions({ value, gates, fanout, config, width, busy, check, onChange }: {
  value: WorkflowPermissions; gates: GraphNode[]; fanout: boolean; config: AppConfig | null; width: number; busy?: boolean; check?: string | null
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
    <div><p className="mb-1.5 text-xs text-muted">操作ごとの扱い</p>
      <dl aria-label="操作ごとの扱い" className="divide-y divide-border rounded-xl border border-border text-sm">
        {table(value.approval_mode, config).map((row) => <div key={row.what} className="flex items-baseline gap-3 px-3 py-1.5"><dt className="min-w-0 flex-1">{row.what}{row.note && <span className="block text-xs text-muted">{row.note}</span>}</dt><dd className={`shrink-0 font-medium ${TONE[row.answer]}`}>{row.answer}</dd></div>)}
        {check && <div className="flex items-baseline gap-3 px-3 py-1.5"><dt className="min-w-0 flex-1">自動チェック <code className="break-all text-xs">{check}</code></dt><dd className={`shrink-0 font-medium ${TONE.自動}`}>自動</dd></div>}
        {!!config?.shell_deny.length && <div className="flex items-baseline gap-3 px-3 py-1.5"><dt className="min-w-0 flex-1">禁止コマンド<span className="block break-words font-mono text-xs text-muted">{config.shell_deny.join('、')}</span></dt><dd className={`shrink-0 font-medium ${TONE.拒否}`}>拒否</dd></div>}
      </dl></div>
    <Rules rules={value.allow_rules} disabled={!!busy} onChange={(allow_rules) => onChange({ ...value, allow_rules })} />
    {gates.length > 0 && <div>
      <p className="mb-1.5 text-xs text-muted">自動で承認</p>
      <div className="space-y-2">{gates.map((gate) => <label key={gate.id} className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1" checked={value.auto_approve.includes(gate.id as GateId)}
          onChange={(event) => onChange({ ...value, auto_approve: event.target.checked ? [...value.auto_approve, gate.id as GateId] : value.auto_approve.filter((id) => id !== gate.id) })} />
        <span>{gate.label}<span className="block text-xs text-muted">{fanout ? FANOUT : CONDITION[gate.id]}</span></span></label>)}</div>
    </div>}
  </fieldset>
}
