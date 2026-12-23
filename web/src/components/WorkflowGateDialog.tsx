import { useState } from 'react'
import { Check, RotateCcw, ShieldAlert, X } from 'lucide-react'
import { api, type InboxApproval } from '../api'

type Props = {
  approval: InboxApproval
  onClose: () => void
  onResolved: () => void
  onError: (error: unknown) => void
}

export default function WorkflowGateDialog({ approval, onClose, onResolved, onError }: Props) {
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const options = approval.gate_options ?? ['approve', 'revise', 'reject']

  async function submit(decision: 'approve' | 'revise' | 'reject') {
    if (!approval.workflow_id || busy) return
    setBusy(true)
    try {
      const updated = await api.answerWorkflowGate(approval.workflow_id, decision, comment.trim())
      window.dispatchEvent(new CustomEvent('omni:workflow-updated', { detail: updated }))
      onResolved()
      onClose()
    } catch (caught) {
      onError(caught)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-3" role="dialog" aria-modal="true" aria-label={approval.title}>
      <div className="flex max-h-[88dvh] w-full max-w-xl flex-col rounded-xl border border-border bg-bg shadow-xl">
        <div className="flex items-center gap-2 border-b border-border px-4 py-3">
          <ShieldAlert className="size-4 shrink-0 text-warn" aria-hidden />
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-sm font-semibold">{approval.title}</h2>
            <p className="truncate text-xs text-muted">{approval.project ? `${approval.project} · ` : ''}{approval.conversation_title}</p>
          </div>
          <button onClick={onClose} className="rounded-lg p-1.5 text-muted hover:text-fg" aria-label="閉じる">
            <X className="size-4" aria-hidden />
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4 text-sm">
          {approval.gate_prompt && <p className="text-fg">{approval.gate_prompt}</p>}
          {approval.plan && (
            <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-surface p-3 font-mono text-xs leading-5">
              {approval.plan}
            </pre>
          )}
          <label className="block space-y-1 text-xs text-muted">
            <span>コメント（修正指示や補足がある場合）</span>
            <textarea
              value={comment}
              onChange={(event) => setComment(event.target.value)}
              rows={3}
              placeholder="例: テストケースを1件追加してください"
              className="w-full rounded-lg border border-border bg-surface p-2 text-sm text-fg outline-none focus:border-accent"
            />
          </label>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border px-4 py-3">
          {options.includes('reject') && (
            <button disabled={busy} onClick={() => void submit('reject')}
              className="rounded-lg border border-danger/50 px-3 py-1.5 text-sm text-danger hover:bg-danger/10 disabled:opacity-50">
              却下して終了
            </button>
          )}
          {options.includes('revise') && (
            <button disabled={busy} onClick={() => void submit('revise')}
              className="flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-raised disabled:opacity-50">
              <RotateCcw className="size-3.5" aria-hidden />修正を指示
            </button>
          )}
          {options.includes('approve') && (
            <button disabled={busy} onClick={() => void submit('approve')}
              className="flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-accent-fg disabled:opacity-50">
              <Check className="size-3.5" aria-hidden />承認して続行
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
