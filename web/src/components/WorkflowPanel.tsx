import { useCallback, useEffect, useMemo, useState } from 'react'
import { Check, Play, RefreshCw, RotateCcw, ShieldAlert, Square, Wrench } from 'lucide-react'
import {
  api,
  type Executor,
  type Target,
  type VerifyContractResponse,
  type WorkflowKind,
  type WorkflowPreset,
  type WorkflowRun,
} from '../api'

const STATUS_LABEL: Record<string, { text: string; tone: string }> = {
  pending: { text: '待機中', tone: 'text-muted' },
  running: { text: '実行中', tone: 'text-accent' },
  waiting_approval: { text: '判断待ち', tone: 'text-warn' },
  paused: { text: '一時停止', tone: 'text-warn' },
  interrupted: { text: '中断', tone: 'text-warn' },
  complete: { text: '完了', tone: 'text-ok' },
  failed: { text: '失敗', tone: 'text-danger' },
  cancelled: { text: '停止済み', tone: 'text-muted' },
}

type ModelOption = { key: string; label: string; target: Target }

function flattenModels(executors: Executor[]): ModelOption[] {
  const out: ModelOption[] = []
  for (const ex of executors) {
    if (!ex.configured) continue
    for (const model of ex.models) {
      out.push({
        key: `${ex.id}::${model.id}`,
        label: `${ex.label} / ${model.name}`,
        target: { provider: ex.id, model: model.id, effort: ex.default?.effort ?? null },
      })
    }
  }
  return out
}

type Props = {
  project: string
  executors: Executor[]
  onChanged?: () => void
}

export default function WorkflowPanel({ project, executors, onChanged }: Props) {
  const options = useMemo(() => flattenModels(executors), [executors])
  const [presets, setPresets] = useState<WorkflowPreset[]>([])
  const [items, setItems] = useState<WorkflowRun[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [contractInfo, setContractInfo] = useState<VerifyContractResponse | null>(null)
  const [verifyCmd, setVerifyCmd] = useState('')
  const [kind, setKind] = useState<WorkflowKind>('verify-fix')
  const [goal, setGoal] = useState('')
  const [tasksText, setTasksText] = useState('')
  const [coderKey, setCoderKey] = useState('')
  const [evaluatorKey, setEvaluatorKey] = useState('')
  const [maxAttempts, setMaxAttempts] = useState(3)
  const [useWorktree, setUseWorktree] = useState(false)
  const [gateComment, setGateComment] = useState('')
  const [busy, setBusy] = useState(false)
  const [savingContract, setSavingContract] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [streamBroken, setStreamBroken] = useState(false)

  useEffect(() => {
    if (!coderKey && options.length > 0) setCoderKey(options[0].key)
    if (!evaluatorKey && options.length > 0) setEvaluatorKey((options[1] ?? options[0]).key)
  }, [options, coderKey, evaluatorKey])

  const loadAll = useCallback(async () => {
    setError(null)
    try {
      const [presetRes, listRes, contractRes] = await Promise.all([
        api.workflowPresets(),
        api.workflows(project),
        api.verifyContract(project),
      ])
      setPresets(presetRes.presets)
      setItems(listRes.workflows)
      setContractInfo(contractRes)
      setVerifyCmd((current) => current || contractRes.contract?.command || contractRes.suggested?.command || '')
      setSelectedId((current) => current && listRes.workflows.some((w) => w.id === current) ? current : (listRes.workflows[0]?.id ?? null))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'ワークフローを読み込めませんでした')
    }
  }, [project])

  useEffect(() => {
    setSelectedId(null)
    setVerifyCmd('')
    void loadAll()
  }, [loadAll])

  const selected = useMemo(() => items.find((item) => item.id === selectedId) ?? null, [items, selectedId])

  const refreshSelected = useCallback(async (id: string) => {
    try {
      const latest = await api.workflow(id)
      setItems((prev) => {
        const idx = prev.findIndex((item) => item.id === id)
        if (idx === -1) return [latest, ...prev]
        const next = [...prev]
        next[idx] = latest
        return next
      })
      onChanged?.()
    } catch {
      /* ignore transient fetch failure; user can refresh manually */
    }
  }, [onChanged])

  useEffect(() => {
    const onExternalUpdate = (event: Event) => {
      const updated = (event as CustomEvent<WorkflowRun>).detail
      if (!updated || updated.project !== project) return
      setItems((prev) => {
        const idx = prev.findIndex((item) => item.id === updated.id)
        if (idx === -1) return [updated, ...prev]
        const next = [...prev]
        next[idx] = updated
        return next
      })
      void refreshSelected(updated.id)
    }
    window.addEventListener('omni:workflow-updated', onExternalUpdate)
    return () => window.removeEventListener('omni:workflow-updated', onExternalUpdate)
  }, [project, refreshSelected])

  useEffect(() => {
    if (!selected || (selected.status !== 'running' && selected.status !== 'pending')) {
      setStreamBroken(false)
      return
    }
    const source = new EventSource(api.workflowEventsUrl(selected.id))
    setStreamBroken(false)
    const sync = () => { void refreshSelected(selected.id) }
    source.addEventListener('step_started', sync)
    source.addEventListener('step_finished', sync)
    source.addEventListener('step_replayed', sync)
    source.addEventListener('gate', sync)
    source.addEventListener('status', (ev) => {
      sync()
      try {
        const data = JSON.parse((ev as MessageEvent).data)
        if (data.status && data.status !== 'running') source.close()
      } catch { /* ignore */ }
    })
    source.onerror = () => {
      setStreamBroken(true)
      source.close()
      sync()
    }
    sync()
    return () => { source.close() }
  }, [selected?.id, selected?.status, refreshSelected])

  const currentPreset = presets.find((p) => p.kind === kind)

  async function saveVerifyCommand() {
    setSavingContract(true)
    setError(null)
    try {
      const res = await api.saveVerifyContract(project, { command: verifyCmd.trim() || null })
      setContractInfo((prev) => prev ? { ...prev, contract: res.contract } : prev)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '検証コマンドを保存できませんでした')
    } finally {
      setSavingContract(false)
    }
  }

  async function startWorkflow() {
    const coder = options.find((o) => o.key === coderKey)?.target
    if (!coder) { setError('利用可能なモデルを選んでください'); return }
    const evaluator = options.find((o) => o.key === evaluatorKey)?.target ?? coder
    const tasks = tasksText.split('\n').map((s) => s.trim()).filter(Boolean)
    if (kind === 'parallel-fanout' && tasks.length === 0) {
      setError('並列実行するタスクを1行ずつ入力してください')
      return
    }
    if (kind !== 'parallel-fanout' && !goal.trim()) {
      setError('目標・指示を入力してください')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const created = await api.createWorkflow({
        kind,
        project,
        goal: goal.trim(),
        tasks,
        coder,
        planner: coder,
        evaluator: kind === 'plan-code-review' ? evaluator : null,
        verify_command: verifyCmd.trim() || null,
        max_attempts: maxAttempts,
        use_worktree: useWorktree,
      })
      setItems((prev) => [created, ...prev])
      setSelectedId(created.id)
      setGoal('')
      setTasksText('')
      onChanged?.()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'ワークフローを開始できませんでした')
    } finally {
      setBusy(false)
    }
  }

  async function answerGate(decision: 'approve' | 'revise' | 'reject') {
    if (!selected) return
    setBusy(true)
    setError(null)
    try {
      const updated = await api.answerWorkflowGate(selected.id, decision, gateComment.trim())
      setGateComment('')
      setItems((prev) => prev.map((w) => w.id === updated.id ? updated : w))
      onChanged?.()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '判断の送信に失敗しました')
    } finally {
      setBusy(false)
    }
  }

  async function resumeSelected() {
    if (!selected) return
    setBusy(true)
    setError(null)
    try {
      const updated = await api.resumeWorkflow(selected.id)
      setItems((prev) => prev.map((w) => w.id === updated.id ? updated : w))
      onChanged?.()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '再開できませんでした')
    } finally {
      setBusy(false)
    }
  }

  async function cancelSelected() {
    if (!selected) return
    setBusy(true)
    try {
      await api.cancelWorkflow(selected.id)
      await refreshSelected(selected.id)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '停止できませんでした')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-3 text-xs">
      {error && <p role="alert" className="mb-2 rounded-lg border border-danger/40 bg-danger/10 p-2 text-danger">{error}</p>}

      <section className="mb-3 space-y-2 rounded-lg border border-border bg-surface p-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 font-medium text-fg">
            <Wrench className="size-3.5 text-muted" aria-hidden />検証コマンド（0トークン）
          </span>
          <button onClick={() => void loadAll()} className="rounded p-1 text-muted hover:text-fg" aria-label="ワークフローを更新" title="更新">
            <RefreshCw className="size-3.5" aria-hidden />
          </button>
        </div>
        <div className="flex gap-1.5">
          <input
            value={verifyCmd}
            onChange={(event) => setVerifyCmd(event.target.value)}
            placeholder={contractInfo?.suggested?.command ?? '例: ./scripts/check や pytest -q'}
            className="min-w-0 flex-1 rounded-lg border border-border bg-bg px-2 py-1 font-mono text-xs outline-none focus:border-accent"
          />
          <button disabled={savingContract} onClick={() => void saveVerifyCommand()}
            className="shrink-0 rounded-lg border border-border px-2 py-1 hover:bg-raised disabled:opacity-50">
            {savingContract ? '保存中…' : '保存'}
          </button>
        </div>
        {contractInfo && !contractInfo.enabled && (
          <p className="text-[11px] text-muted">※ 自動検証コマンドの実行には `.env` の `OMNI_ALLOW_TERMINAL=true` が必要です</p>
        )}
      </section>

      <section className="mb-3 space-y-2 rounded-lg border border-border bg-surface p-2.5">
        <label className="block space-y-1">
          <span className="font-medium text-fg">ワークフロー種別</span>
          <select value={kind} onChange={(event) => setKind(event.target.value as WorkflowKind)}
            className="w-full rounded-lg border border-border bg-bg px-2 py-1.5 text-xs outline-none">
            {(presets.length > 0 ? presets : [{ kind: 'verify-fix' as WorkflowKind, name: '自動検証ループ（Verify-Fix）', description: '', supports_evaluator: false, supports_tasks: false, supports_worktree: true }]).map((p) => (
              <option key={p.kind} value={p.kind}>{p.name}</option>
            ))}
          </select>
        </label>
        {currentPreset && <p className="text-[11px] text-muted">{currentPreset.description}</p>}

        {kind === 'parallel-fanout' ? (
          <label className="block space-y-1">
            <span className="text-muted">並列タスク（1行につき1タスク）</span>
            <textarea value={tasksText} onChange={(e) => setTasksText(e.target.value)} rows={3}
              placeholder={'例:\nAPI のエラーハンドリングを改善\nユニットテストを追加'}
              className="w-full rounded-lg border border-border bg-bg p-2 text-xs outline-none focus:border-accent" />
          </label>
        ) : (
          <label className="block space-y-1">
            <span className="text-muted">目標・指示</span>
            <textarea value={goal} onChange={(e) => setGoal(e.target.value)} rows={3}
              placeholder="例: バグを修正して検証コマンドが通るまで直してください"
              className="w-full rounded-lg border border-border bg-bg p-2 text-xs outline-none focus:border-accent" />
          </label>
        )}

        <div className="grid grid-cols-1 gap-2">
          <label className="block space-y-1">
            <span className="text-muted">実行モデル（Coder / Planner）</span>
            <select value={coderKey} onChange={(e) => setCoderKey(e.target.value)}
              className="w-full rounded-lg border border-border bg-bg px-2 py-1 text-xs outline-none">
              {options.length === 0 && <option value="">利用可能なモデルなし</option>}
              {options.map((opt) => <option key={opt.key} value={opt.key}>{opt.label}</option>)}
            </select>
          </label>
          {kind === 'plan-code-review' && (
            <label className="block space-y-1">
              <span className="text-muted">レビュー用モデル（別モデル Evaluator）</span>
              <select value={evaluatorKey} onChange={(e) => setEvaluatorKey(e.target.value)}
                className="w-full rounded-lg border border-border bg-bg px-2 py-1 text-xs outline-none">
                {options.map((opt) => <option key={opt.key} value={opt.key}>{opt.label}</option>)}
              </select>
            </label>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <label className="flex items-center gap-1.5 text-muted">
            <input type="checkbox" checked={useWorktree} onChange={(e) => setUseWorktree(e.target.checked)} />
            <span>隔離 Worktree で実行</span>
          </label>
          <label className="flex items-center gap-1 text-muted">
            <span>最大試行</span>
            <input type="number" min={1} max={10} value={maxAttempts}
              onChange={(e) => setMaxAttempts(Math.max(1, Math.min(10, Number(e.target.value) || 1)))}
              className="w-12 rounded border border-border bg-bg px-1.5 py-0.5 text-center text-fg" />
          </label>
          <button disabled={busy || options.length === 0} onClick={() => void startWorkflow()}
            className="flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 font-medium text-accent-fg disabled:opacity-50">
            <Play className="size-3.5" aria-hidden />開始
          </button>
        </div>
      </section>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="font-medium text-muted">実行履歴（{items.length}件）</h3>
          {streamBroken && (
            <button onClick={() => selected && void refreshSelected(selected.id)} className="text-accent hover:underline">
              再取得
            </button>
          )}
        </div>
        {items.length === 0 && <p className="py-2 text-muted">まだ自動実行の履歴はありません</p>}
        <div className="space-y-1">
          {items.map((item) => {
            const meta = STATUS_LABEL[item.status] ?? { text: item.status, tone: 'text-muted' }
            return (
              <button key={item.id} onClick={() => setSelectedId(item.id)}
                className={`flex w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left ${selected?.id === item.id ? 'border-accent bg-raised' : 'border-border hover:bg-raised/60'}`}>
                <span className="min-w-0 flex-1 truncate text-fg">{item.title}</span>
                <span className={`shrink-0 font-medium ${meta.tone}`}>{meta.text}</span>
              </button>
            )
          })}
        </div>

        {selected && (
          <div className="mt-2 space-y-2 rounded-lg border border-border bg-surface p-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate font-medium text-fg">{selected.title}</p>
                <p className="text-[11px] text-muted">{selected.kind} · ステップ {selected.steps.length}</p>
              </div>
              <div className="flex shrink-0 gap-1">
                {(selected.status === 'interrupted' || selected.status === 'paused') && (
                  <button disabled={busy} onClick={() => void resumeSelected()}
                    className="flex items-center gap-1 rounded border border-accent px-2 py-1 text-accent hover:bg-accent/10">
                    <RotateCcw className="size-3" aria-hidden />再開
                  </button>
                )}
                {(selected.status === 'running' || selected.status === 'waiting_approval') && (
                  <button disabled={busy} onClick={() => void cancelSelected()}
                    className="flex items-center gap-1 rounded border border-border px-2 py-1 text-muted hover:text-danger">
                    <Square className="size-3" aria-hidden />停止
                  </button>
                )}
              </div>
            </div>

            {selected.error && (
              <p className="rounded border border-danger/40 bg-danger/10 p-2 text-danger">{selected.error.message}</p>
            )}

            {selected.status === 'waiting_approval' && selected.pending_gate && (
              <div className="space-y-2 rounded-lg border border-warn/50 bg-warn/10 p-2.5">
                <p className="flex items-center gap-1 font-semibold text-warn">
                  <ShieldAlert className="size-3.5" aria-hidden />{selected.pending_gate.title}
                </p>
                <p className="text-fg">{selected.pending_gate.prompt}</p>
                {selected.pending_gate.preview && (
                  <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded border border-border bg-bg p-2 font-mono text-[11px]">
                    {selected.pending_gate.preview}
                  </pre>
                )}
                <textarea value={gateComment} onChange={(e) => setGateComment(e.target.value)} rows={2}
                  placeholder="修正指示・コメント（任意）"
                  className="w-full rounded border border-border bg-bg p-1.5 text-xs outline-none" />
                <div className="flex flex-wrap gap-1.5">
                  {selected.pending_gate.options.includes('approve') && (
                    <button disabled={busy} onClick={() => void answerGate('approve')}
                      className="flex items-center gap-1 rounded bg-accent px-2.5 py-1 font-medium text-accent-fg disabled:opacity-50">
                      <Check className="size-3" aria-hidden />承認して続行
                    </button>
                  )}
                  {selected.pending_gate.options.includes('revise') && (
                    <button disabled={busy} onClick={() => void answerGate('revise')}
                      className="rounded border border-border bg-bg px-2.5 py-1 hover:bg-raised disabled:opacity-50">
                      修正を指示
                    </button>
                  )}
                  {selected.pending_gate.options.includes('reject') && (
                    <button disabled={busy} onClick={() => void answerGate('reject')}
                      className="rounded border border-danger/50 px-2.5 py-1 text-danger hover:bg-danger/10 disabled:opacity-50">
                      却下
                    </button>
                  )}
                </div>
              </div>
            )}

            <ol className="space-y-1.5">
              {selected.steps.map((step) => (
                <li key={step.idempotency_key} className="rounded border border-border bg-bg px-2 py-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-medium text-fg">{step.step_seq + 1}. {step.node_id}</span>
                    <span className={step.status === 'ok' ? 'text-ok' : step.status === 'fail' ? 'text-danger' : 'text-warn'}>
                      {step.status}
                    </span>
                  </div>
                  {step.summary && <p className="mt-0.5 whitespace-pre-wrap text-[11px] text-muted">{step.summary}</p>}
                </li>
              ))}
            </ol>
          </div>
        )}
      </section>
    </div>
  )
}
