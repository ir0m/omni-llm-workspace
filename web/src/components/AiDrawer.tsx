/** Context-aware AI side drawer (spec.md P3: AI on every screen with minimal-token context). */
import { useEffect, useRef, useState } from 'react'
import { ArrowUp, ExternalLink, LoaderCircle, Sparkles, X } from 'lucide-react'
import { api, joinText, uploadAttachment, type AiContextPack, type Block, type Executor, type Target } from '../api'
import { applyUpdate } from '../blocks'
import { useBackClose } from '../backClose'
import { firstTarget, startTarget, usable } from './ExecutorPicker'
import { Markdown } from './MessageView'
import { StepSlider } from './StepSlider'

const EFFORT_LABEL: Record<string, string> = { low: '低', medium: '中', high: '高', xhigh: '最高', max: '最大' }
const KIND_BADGE: Record<Executor['kind'], string> = { local: 'ローカル', api: 'クラウドAPI', subscription: 'サブスク' }

export default function AiDrawer({ open, onClose, executors, context, onOpenConversation, onChanged, onError }: {
  open: boolean
  onClose: () => void
  executors: Executor[]
  context: AiContextPack | null
  onOpenConversation: (id: string) => void
  onChanged: () => void
  onError: (error: unknown) => void
}) {
  useBackClose(open, onClose)
  const mode = context?.mode ?? 'chat'
  const [target, setTarget] = useState<Target | null>(null)
  const [prompt, setPrompt] = useState('')
  const [includeContext, setIncludeContext] = useState(true)
  const [includeLog, setIncludeLog] = useState(false)
  const [busy, setBusy] = useState(false)
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [blocks, setBlocks] = useState<Block[]>([])
  const [localError, setLocalError] = useState<string | null>(null)
  const sourceRef = useRef<EventSource | null>(null)

  useEffect(() => {
    if (!target) {
      const initial = firstTarget(executors, mode) ?? firstTarget(executors, 'chat')
      if (initial) setTarget(initial)
    }
  }, [executors, mode, target])

  useEffect(() => () => { sourceRef.current?.close() }, [])

  if (!open) return null

  const executor = executors.find((item) => item.id === target?.provider)
  const model = executor?.models.find((item) => item.id === target?.model)

  async function run(textInput: string) {
    const trimmed = textInput.trim()
    if (!trimmed || !target || busy) return
    setBusy(true)
    setLocalError(null)
    setBlocks([])
    sourceRef.current?.close()
    try {
      const parts: string[] = []
      const attachmentIds: string[] = []
      if (includeContext && context) {
        if (context.promptPrefix) parts.push(context.promptPrefix)
        if (context.imageBlob) {
          const captured = await context.imageBlob()
          if (captured) {
            const uploaded = await uploadAttachment(captured.blob, captured.name)
            attachmentIds.push(uploaded.id)
          }
        }
      }
      if (includeLog) {
        const log = await api.sharedLog({ project: context?.project ?? undefined, limit: 8, max_chars: 1000 })
        if (log.entries.length > 0) parts.push(`## サーバー共有ログ（直近）\n${log.digest}`)
      }
      parts.push(trimmed)
      const fullText = parts.join('\n\n')
      const chosenMode = context?.project && executor?.modes.includes('code') && context.mode === 'code' ? 'code' : 'chat'
      const conv = await api.create({
        temporary: false,
        mode: chosenMode,
        project: chosenMode === 'code' ? context?.project ?? null : null,
      })
      setConversationId(conv.id)
      onChanged()
      const started = await api.send(conv.id, {
        text: fullText,
        provider: target.provider,
        model: target.model,
        effort: target.effort ?? null,
        attachments: attachmentIds,
      })
      setPrompt('')
      const events = new EventSource(`/api/runs/${started.run_id}/events`)
      sourceRef.current = events
      events.addEventListener('update', (event) => {
        const update = JSON.parse((event as MessageEvent).data)
        if (update.sessionUpdate !== 'usage_update') {
          setBlocks((prev) => applyUpdate(prev, update))
        }
      })
      events.addEventListener('status', (event) => {
        const data = JSON.parse((event as MessageEvent).data)
        if (data.status !== 'running') {
          events.close()
          sourceRef.current = null
          setBusy(false)
          if (data.status === 'error' && data.error?.message) setLocalError(data.error.message)
          onChanged()
        }
      })
      events.onerror = () => {
        if (events.readyState === EventSource.CLOSED) {
          sourceRef.current = null
          setBusy(false)
        }
      }
    } catch (caught) {
      setBusy(false)
      setLocalError(caught instanceof Error ? caught.message : '送信に失敗しました')
      onError(caught)
    }
  }

  const replyText = joinText(blocks.filter((b): b is { type: 'text'; text: string } => b.type === 'text').map((b) => b.text))

  return (
    <aside aria-label="AI パネル"
      className="ui-enter-left fixed inset-y-0 right-0 z-50 flex w-full max-w-md flex-col border-l border-border bg-bg/95 shadow-2xl backdrop-blur-md lg:static lg:z-auto lg:w-96 lg:shrink-0 lg:shadow-none">
      <header className="flex items-center gap-2 border-b border-border px-3 py-2">
        <Sparkles className="size-4 text-accent" aria-hidden />
        <h2 className="flex-1 text-sm font-semibold">AI パネル</h2>
        {conversationId && (
          <button onClick={() => { onClose(); onOpenConversation(conversationId) }}
            className="flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs text-muted hover:text-fg">
            <ExternalLink className="size-3.5" aria-hidden />AI画面で開く
          </button>
        )}
        <button onClick={onClose} aria-label="AI パネルを閉じる" className="rounded-lg p-1.5 text-muted hover:text-fg">
          <X className="size-4" aria-hidden />
        </button>
      </header>

      <div className="space-y-2 border-b border-border bg-surface/60 px-3 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <select aria-label="AIパネルの実行元" value={target?.provider ?? ''}
            onChange={(event) => {
              const next = executors.find((item) => item.id === event.target.value)
              if (next) setTarget(startTarget(next))
            }}
            className="max-w-36 truncate rounded-lg border border-border bg-bg px-2 py-1">
            {executors.filter((item) => usable(item, 'chat') || usable(item, 'code')).map((item) => (
              <option key={item.id} value={item.id}>{item.label}</option>
            ))}
          </select>
          {executor && (
            <select aria-label="AIパネルのモデル" value={target?.model ?? ''}
              onChange={(event) => target && setTarget({ ...target, model: event.target.value, effort: null })}
              className="min-w-0 flex-1 truncate rounded-lg border border-border bg-bg px-2 py-1">
              {executor.models.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          )}
          {model && model.efforts.length > 0 && target && (
            <StepSlider
              ariaLabel="AIパネルの思考の深さ"
              prefix="深さ"
              compact
              options={[
                { value: '', label: '既定' },
                ...model.efforts.map((effort) => ({ value: effort, label: EFFORT_LABEL[effort] ?? effort })),
              ]}
              value={target.effort ?? ''}
              onChange={(value) => setTarget({ ...target, effort: value || null })}
            />
          )}
        </div>
        {executor && (
          <div className="flex items-center gap-2 text-[11px] text-muted">
            <span className={`rounded-full px-2 py-0.5 ${executor.kind === 'local' ? 'bg-ok/15 text-ok' : 'bg-raised text-fg'}`}>
              送信先: {KIND_BADGE[executor.kind]}
            </span>
            {context && <span className="truncate">{context.sourceLabel}</span>}
          </div>
        )}
        {context && (
          <label className="flex items-start gap-2 text-muted">
            <input type="checkbox" checked={includeContext} onChange={(event) => setIncludeContext(event.target.checked)} className="mt-0.5" />
            <span className="min-w-0 flex-1">最小文脈を添付（{context.summary}）</span>
          </label>
        )}
        <label className="flex items-center gap-2 text-muted">
          <input type="checkbox" checked={includeLog} onChange={(event) => setIncludeLog(event.target.checked)} />
          <span>サーバー共有ログの要約を添える（省トークン）</span>
        </label>
        {context && context.presets.length > 0 && (
          <div className="flex flex-wrap gap-1 pt-0.5">
            {context.presets.map((preset) => (
              <button key={preset.label} disabled={busy || !target} onClick={() => void run(preset.prompt)}
                className="ui-pop rounded-full border border-border bg-bg px-2.5 py-1 text-[11px] hover:border-accent hover:text-accent disabled:opacity-40">
                {preset.label}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3 text-sm">
        {localError && <p role="alert" className="mb-2 rounded-lg border border-danger/40 p-2 text-xs text-danger">{localError}</p>}
        {busy && !replyText && (
          <p className="flex items-center gap-2 text-muted"><LoaderCircle className="size-4 animate-spin" aria-hidden />応答を生成中…</p>
        )}
        {replyText ? <Markdown text={replyText} /> : !busy && (
          <p className="text-xs text-muted">開いているファイル・PDFページ・手書きノート・エラー出力の最小文脈だけを抜き出して AI に頼めます。</p>
        )}
      </div>

      <form onSubmit={(event) => { event.preventDefault(); void run(prompt) }} className="border-t border-border p-2">
        <div className="flex items-end gap-1.5 rounded-xl border border-border bg-surface p-1.5">
          <textarea
            aria-label="AI パネルへの指示"
            rows={2}
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                event.preventDefault()
                void run(prompt)
              }
            }}
            placeholder="この画面の内容について質問・依頼…"
            className="min-w-0 flex-1 resize-none bg-transparent px-1.5 py-1 text-sm outline-none"
          />
          <button type="submit" disabled={busy || !prompt.trim() || !target} aria-label="AIパネルから送信"
            className="rounded-lg bg-accent p-2 text-accent-fg disabled:opacity-40">
            <ArrowUp className="size-4" aria-hidden />
          </button>
        </div>
      </form>
    </aside>
  )
}
