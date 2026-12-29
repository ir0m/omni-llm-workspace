import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowUp, BookOpen, ExternalLink, File as FileIcon, MessageSquarePlus, Mic, MicOff, Paperclip, SlidersHorizontal, Sparkles, Square, Timer, Workflow, Wrench, X } from 'lucide-react'
import {
  api, attachmentsOf, attachmentUrl, textOf, uploadAttachment, type AiContextPack, type AttachmentInfo, type ApprovalMode, type BlueprintAsset, type Draft, type Mode,
  type McpServer, type PermissionAsk, type Target,
} from '../api'
import { consumeStockDraft, portfolioDraftUrl } from '../journal'
import { useConversation } from '../useConversation'
import { askToNotify } from '../notify'
import ApprovalCard from './ApprovalCard'
import ContextPanel from './ContextPanel'
import { dictationUnavailable, LANGUAGES, saveLanguage, savedLanguage, useDictation } from '../dictation'
import { useSpaceHold } from '../spaceHold'
import { useComposerFold } from '../composerFold'
import ExecutorPicker, { firstTarget, startTarget, usable } from './ExecutorPicker'
import type { Shell } from '../shell'
import type { Place, Tab } from '../spaces'
import MessageView from './MessageView'
import PlanBar from './PlanBar'
import ProjectPicker from './ProjectPicker'
import UsageMeter, { usageHigh } from './UsageMeter'
import { attach, sizeLabel } from '../attach'

const LAST_TARGET = 'omni.lastTarget'
const AGENT_IDS = new Set(['codex', 'claude_code', 'claude_code_api', 'agy', 'opencode_free'])
const APPROVAL_LABEL: Record<ApprovalMode, string> = { ask: '承認: 確認', auto_edit: '承認: 編集自動', auto: '承認: 全自動' }
const LEVELS: ApprovalMode[] = ['ask', 'auto_edit', 'auto']
const AGENT_LABEL: Record<string, string> = {
  opencode: 'OpenCode', codex: 'Codex', claude_code: 'Claude Code', claude_code_api: 'Claude Code', agy: 'Antigravity',
}

function savedTarget(mode: Mode): Target | null {
  try {
    const saved = JSON.parse(localStorage.getItem(`${LAST_TARGET}.${mode}`) ?? 'null')
    return saved && typeof saved.provider === 'string' && typeof saved.model === 'string'
      ? { provider: saved.provider, model: saved.model, effort: typeof saved.effort === 'string' ? saved.effort : null } : null
  } catch {
    return null
  }
}

// What was typed survives switching tabs, leaving the page and reloads. `slot` is the conversation, or "new.<tab>" before there is one.
const INPUT = 'omni.input'
// Also retain drafts within this page when browser storage is disabled or full.
const inputs = new Map<string, string>()
// Settings chosen for a conversation that doesn't exist yet, by tab
const drafts = new Map<string, Draft>()
const slotOf = (tab: Tab) => tab.ref ?? `new.${tab.id}`

function readInput(slot: string): string {
  if (inputs.has(slot)) return inputs.get(slot)!
  try {
    return localStorage.getItem(`${INPUT}.${slot}`) ?? ''
  } catch {
    return ''
  }
}

function writeInput(slot: string, text: string) {
  inputs.set(slot, text)
  try {
    if (text) localStorage.setItem(`${INPUT}.${slot}`, text)
    else localStorage.removeItem(`${INPUT}.${slot}`)
  } catch {
    // The in-memory draft remains available until the page is reloaded.
  }
}

/** A tab was closed: what was typed there for a new conversation goes with it. */
export function forgetDraft(tab: string) {
  const slot = `new.${tab}`
  drafts.delete(tab)
  pendingFiles.delete(slot)
  if (readInput(slot)) writeInput(slot, '')
  inputs.delete(slot)
}

// Uploaded files waiting to be sent stay with their conversation while this page is open
type Pending = { key: string; name: string; size: number; preview: string | null; info: AttachmentInfo | null; error: string | null }
const pendingFiles = new Map<string, AttachmentInfo[]>()
const fromInfo = (info: AttachmentInfo): Pending => ({ key: info.id, name: info.name, size: info.size, info, error: null,
  preview: info.kind === 'image' ? attachmentUrl(info.id) : null })

const touch = typeof window !== 'undefined' && window.matchMedia?.('(pointer: coarse)').matches

type Props = {
  tab: Tab
  shell: Shell
  /** Pixels of the pane */
  width: number
  visible: boolean
  /** The focused tab: its state is in the window title */
  active: boolean
  /** A part of another view this chat is about; sent with the first message */
  context: AiContextPack | null
  onContextUsed: () => void
  /** Where the pane's header takes buttons of the view */
  actions: HTMLElement | null
  onPlace: (place: Place, replace?: boolean) => boolean
}

const MODE: Record<Mode, { label: string; about: string }> = {
  chat: { label: 'Chat', about: '質問・相談。ファイルは変更しません' },
  code: { label: 'Code', about: 'エージェントがプロジェクトのファイルを読み書きします' },
}

function ModeToggle({ mode, onChange }: { mode: Mode; onChange: (mode: Mode) => void }) {
  return (
    <div className="flex shrink-0 rounded-lg border border-border p-0.5 text-sm" role="radiogroup" aria-label="モード">
      {(['chat', 'code'] as const).map((item) => (
        <button
          key={item}
          role="radio"
          aria-checked={mode === item}
          title={MODE[item].about}
          onClick={() => onChange(item)}
          className={`rounded-md px-2.5 py-1 ${mode === item ? 'bg-accent text-accent-fg' : 'text-muted hover:text-fg'}`}
        >
          {MODE[item].label}
        </button>
      ))}
    </div>
  )
}

export default function ChatView(props: Props) {
  const { tab, shell, visible, active, context, onContextUsed, onPlace } = props
  const { executors, onError, config, projects, refreshConversations: onChanged } = shell
  const conversationId = tab.ref
  const slot = slotOf(tab)
  const { detail, setDetail, live, reconnecting, load, follow, isActive } = useConversation(conversationId, visible, {
    onChanged, onError, onMissing: () => onPlace({ kind: 'start', project: tab.project, ref: null }, true),
    onRunFinished: () => { shell.refreshExecutors(); shell.refreshInbox(); void shell.refreshProjects() },
  })
  const [draft, setDraft] = useState<Draft>(() => drafts.get(tab.id)
    ?? { temporary: false, mode: context?.mode ?? (tab.project ? 'code' : 'chat'), project: tab.project })
  useEffect(() => { if (!conversationId) drafts.set(tab.id, draft) }, [conversationId, tab.id, draft])
  // Something new to ask about arrived in this tab
  const [about, setAbout] = useState(context)
  if (about !== context) {
    setAbout(context)
    if (context && !conversationId) setDraft((current) => ({ ...current, mode: context.mode, project: context.project }))
  }
  // The tab knows its project (its name and links in the header, a reload)
  const known = detail ? detail.project : conversationId ? undefined : draft.project
  useEffect(() => {
    if (known !== undefined && known !== tab.project) onPlace({ kind: 'chat', project: known, ref: tab.ref }, true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [known])
  const [target, setTarget] = useState<Target | null>(null)
  const [input, setInput] = useState(() => {
    const existing = readInput(slot)
    if (existing) return existing
    if (!conversationId) {
      const stock = consumeStockDraft()
      if (stock) return stock.prompt
    }
    return ''
  })
  const [promptMenuOpen, setPromptMenuOpen] = useState(false)
  const [prompts, setPrompts] = useState<BlueprintAsset[] | null>(null)
  const openPromptMenu = () => {
    setPromptMenuOpen((open) => {
      const next = !open
      if (next && prompts === null) {
        api.blueprints().then((data) => setPrompts(data.prompts)).catch(() => setPrompts([]))
      }
      return next
    })
  }
  const sendToPortfolio = () => {
    const lastAssistant = [...(detail?.messages ?? [])].reverse().find((m) => m.role === 'assistant')
    const body = (lastAssistant ? textOf(lastAssistant) : '') || input.trim()
    if (!body) return
    const title = detail?.title || body.split('\n')[0].replace(/^#+\s*/, '').slice(0, 80)
    window.open(portfolioDraftUrl(title, body, 'dev'), '_blank', 'noopener')
  }
  const composer = useRef<HTMLTextAreaElement>(null)
  // A new chat gets the keyboard at once (on touch screens it would open the on-screen keyboard)
  useEffect(() => { if (active && !conversationId && !touch) composer.current?.focus() }, [active, conversationId])
  const [voiceLanguage, setVoiceLanguage] = useState(savedLanguage)
  const dictation = useDictation({ text: input, language: voiceLanguage, onText: setInput, onError: (message) => onError(new Error(message)) })
  const [voiceBlocked] = useState(dictationUnavailable)
  const [localVoiceBlocked] = useState(() => dictationUnavailable(true))
  const hold = useSpaceHold({
    available: !localVoiceBlocked,
    onRestore: setInput,
    onStart: (text) => dictation.start(text, true),
    onStop: () => dictation.stop(),
    onCancel: () => dictation.cancel(),
  })
  useEffect(() => writeInput(slot, input), [slot, input])
  const [sending, setSending] = useState(false)
  const [pending, setPending] = useState<Pending[]>(() => (pendingFiles.get(slot) ?? []).map(fromInfo))
  const [dragging, setDragging] = useState(false)
  const picker = useRef<HTMLInputElement>(null)
  useEffect(() => {
    const ready = pending.flatMap((item) => item.info ? [item.info] : [])
    if (ready.length) pendingFiles.set(slot, ready)
    else pendingFiles.delete(slot)
  }, [slot, pending])
  // Local previews of photos being uploaded are released when they leave the list or the view
  const previews = useRef(new Set<string>())
  useEffect(() => () => previews.current.forEach((url) => URL.revokeObjectURL(url)), [])
  const ready = pending.flatMap((item) => item.info ? [item.info] : [])
  const uploading = pending.some((item) => !item.info && !item.error)
  const [mcpServers, setMcpServers] = useState<McpServer[]>([])
  useEffect(() => {
    let active = true
    if (!config?.allow_mcp || !config.capabilities?.includes('mcp')) {
      setMcpServers([])
      return
    }
    api.mcp().then((data) => {
      if (active) setMcpServers(data.servers.filter((server) => server.enabled && server.usable))
    }).catch(() => { if (active) setMcpServers([]) })
    return () => { active = false }
  }, [config])
  const [followup, setFollowup] = useState<{ text: string; files: AttachmentInfo[] } | null>(null)
  // "Continue with another executor" after a usage limit: the message to send again and where to
  const [retry, setRetry] = useState<{ text: string; files: AttachmentInfo[]; target: Target | null } | null>(null)
  const fold = useComposerFold()
  const sendLock = useRef(false)
  const inputValue = useRef(input)
  inputValue.current = input
  const scroller = useRef<HTMLDivElement>(null)
  const stick = useRef(true)
  const lastBottom = useRef(0)
  const inputRequest = useRef<{ runId: string; id: string; text: string } | null>(null)
  const restored = useRef(new Set<string>())
  const canInput = config?.capabilities?.includes('run_input') ?? false

  const mode: Mode = detail ? detail.mode : draft.mode
  const project = detail ? detail.project : draft.project
  const temporary = detail ? detail.temporary : draft.temporary
  const approval: ApprovalMode = (detail ? detail.approval_mode : draft.approval_mode) ?? config?.approval_default ?? 'auto_edit'
  const planning = !!(detail ? detail.plan_mode : draft.plan_mode)

  // Persist the recovered text before acknowledging it, including when the screen was closed at completion.
  useEffect(() => {
    if (!conversationId || sending) return
    const returned = detail?.pending_inputs?.filter((item) => item.status === 'returned') ?? []
    for (const item of returned) {
      const key = `${INPUT}.restored.${item.id}`
      let saved = false
      try { saved = localStorage.getItem(key) === '1' } catch { /* storage disabled */ }
      if (!restored.current.has(item.id) && !saved) {
        restored.current.add(item.id)
        setInput((current) => {
          const next = current ? `${current}\n\n${item.text}` : item.text
          writeInput(slot, next)
          try { localStorage.setItem(key, '1') } catch { /* storage disabled */ }
          return next
        })
      }
      api.removeInput(conversationId, item.id).then(() => {
        try { localStorage.removeItem(key) } catch { /* storage disabled */ }
        setDetail((current) => current ? {
          ...current, pending_inputs: current.pending_inputs?.filter((entry) => entry.id !== item.id),
        } : current)
      }).catch(onError)
    }
  }, [conversationId, slot, detail?.pending_inputs, onError, sending])

  // Start from the conversation's last choice, else the last choice in this mode, else the first usable one
  useEffect(() => {
    if (target) return
    if (conversationId && !detail) return
    let initial = detail?.target ?? savedTarget(mode) ?? firstTarget(executors, mode)
    // A new conversation keeps the last executor but starts with that executor's default model, if one is set
    const chosen = !conversationId && initial ? executors.find((item) => item.id === initial?.provider) : undefined
    if (chosen?.default) initial = startTarget(chosen)
    if (initial && !initial.model) {
      const model = executors.find((item) => item.id === initial?.provider)?.models[0]?.id
      if (!model) return
      initial = { ...initial, model }
    }
    if (initial) setTarget(initial)
  }, [conversationId, detail, executors, target, mode])

  useEffect(() => {
    const focus = () => {
      if (visible && conversationId && !live && !sending) load(conversationId).catch(onError)
    }
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [visible, conversationId, live, sending, load, onError])

  // Follow changes in scroll range, including replies received while this tab was hidden.
  // Rewriting scrollTop on unrelated renders can wake overlay scrollbars.
  useLayoutEffect(() => {
    const element = scroller.current
    if (!element) return
    const bottom = element.scrollHeight - element.clientHeight
    if (bottom === lastBottom.current) return
    lastBottom.current = bottom
    if (stick.current && bottom - element.scrollTop > 1) element.scrollTop = bottom
  })

  // The window title shows what is waiting
  useEffect(() => {
    if (!active) return
    const base = detail?.title ? `${detail.title} · Workspace` : 'Workspace'
    document.title = live?.permissions.length ? `（承認待ち）${base}` : live ? `（応答中）${base}` : base
  }, [active, live, detail?.title])

  function chooseTarget(next: Target) {
    setTarget(next)
    try { localStorage.setItem(`${LAST_TARGET}.${mode}`, JSON.stringify(next)) } catch { /* storage disabled or full */ }
  }

  async function change(patch: { mode?: Mode; project?: string; approval_mode?: ApprovalMode; plan_mode?: boolean; clear_allow_rules?: boolean; mcp_off?: string[] }) {
    if (!detail) {
      const { clear_allow_rules: _clear, ...rest } = patch
      setDraft((current) => ({ ...current, ...rest }))
      return
    }
    try {
      setDetail({ ...detail, ...(await api.update(detail.id, patch)) })
      onChanged()
    } catch (error) {
      onError(error)
    }
  }

  function changeMode(next: Mode) {
    if (next === mode) return
    const current = executors.find((item) => item.id === target?.provider)
    if (current && !usable(current, next)) setTarget(savedTarget(next) ?? firstTarget(executors, next))
    change({ mode: next })
  }

  const executor = executors.find((item) => item.id === target?.provider)
  // MCP tools: Chat with an API or local model. Agents keep their own MCP settings.
  const mcpOff = (detail ? detail.mcp_off : draft.mcp_off) ?? []
  const mcpShown = mode === 'chat' && executor && !AGENT_IDS.has(executor.id) ? mcpServers : []
  const blocked = detail?.sync_error ? detail.sync_error
    : conversationId && !detail ? '会話を読み込んでいます'
    : mode === 'code' && !project ? 'プロジェクトを選んでください'
    : target && !executor ? '選択した実行元が見つかりません。実行元を選び直してください'
    : executor && !usable(executor, mode) ? (mode === 'code' ? 'この実行元は Code で使えません' : 'この実行元は Chat で使えません')
    : null

  function addFiles(list: FileList | File[]) {
    const chosen = Array.from(list).slice(0, Math.max(0, 10 - pending.length))
    if (list.length > chosen.length) onError(new Error('添付できるファイルは1回に10個までです'))
    for (const file of chosen) {
      const key = crypto.randomUUID()
      const preview = file.type.startsWith('image/') ? URL.createObjectURL(file) : null
      if (preview) previews.current.add(preview)
      setPending((current) => [...current, { key, name: file.name || '貼り付けた画像', size: file.size, preview, info: null, error: null }])
      attach(file).then((info) => {
        setPending((current) => current.map((item) => item.key === key ? { ...item, info, name: info.name, size: info.size } : item))
      }).catch((reason) => {
        setPending((current) => current.map((item) => item.key === key
          ? { ...item, error: reason instanceof Error ? reason.message : 'アップロードできませんでした' } : item))
      })
    }
  }

  function removeFile(key: string) {
    setPending((current) => {
      const item = current.find((entry) => entry.key === key)
      if (item?.preview && previews.current.has(item.preview)) {
        URL.revokeObjectURL(item.preview)
        previews.current.delete(item.preview)
      }
      return current.filter((entry) => entry.key !== key)
    })
  }

  const sendText = useCallback(async (typed: string, files: AttachmentInfo[] = []) => {
    let text = typed
    // Instructions added while an agent works are text only
    if (live) files = []
    if ((!text && !files.length) || !target || sendLock.current || sending || blocked || (live && !canInput)) return
    dictation.cancel()  // what was dictated is in `text`; a late result must not put it back in the field
    sendLock.current = true
    setSending(true)
    if (mode === 'code') askToNotify()
    let id = conversationId
    try {
      if (!live && context) {
        text = `${typed}\n\n${context.promptPrefix}`  // the question first: the conversation is named after it
        const image = await context.imageBlob?.()
        if (image) files = [...files, await uploadAttachment(image.blob, image.name)]
      }
      if (live) {
        const previous = inputRequest.current
        const attempt = previous?.runId === live.runId && previous.text === text ? previous
          : { runId: live.runId, id: crypto.randomUUID(), text }
        inputRequest.current = attempt
        const result = await api.input(live.runId, attempt.id, text)
        inputRequest.current = null
        if (!isActive()) return
        setInput((current) => current.trim() === text ? '' : current)
        if (result.status === 'returned') onError(new Error('追加指示の送信結果を確認できません。入力欄に戻します。履歴を確認してから再送してください。'))
        if (conversationId) await load(conversationId)
        return
      }
      if (!id) {
        id = (await api.create(draft)).id
        onChanged()
      }
      const started = await api.send(id, { text, provider: target.provider, model: target.model, effort: target.effort,
        attachments: files.map((file) => file.id) })
      const sent = new Set(files.map((file) => file.id))
      setPending((current) => current.filter((item) => !item.info || !sent.has(item.info.id)))
      onChanged()
      if (context) onContextUsed()
      if (!isActive()) return
      setInput((current) => (current.trim() === typed ? '' : current))
      stick.current = true
      if (id !== conversationId) {
        writeInput(id, inputValue.current.trim() === typed ? '' : inputValue.current)
        writeInput(slot, '')  // this view unmounts before its own effect would clear the draft
        pendingFiles.delete(slot)
        drafts.delete(tab.id)
        onPlace({ kind: 'chat', project: draft.project, ref: id }, true)  // this view is replaced by one for the new conversation, which follows the run
      } else {
        setDetail((current) =>
          current ? { ...current, messages: [...current.messages, started.user_message, started.assistant_message] } : current,
        )
        follow(started.run_id, started.assistant_message.id)
      }
    } catch (error) {
      if (isActive()) {
        if (id && !conversationId) {
          // The conversation already exists even if sending failed. Open it with the draft
          // intact, so retrying cannot create duplicates and later settings changes apply to it.
          writeInput(id, inputValue.current)
          writeInput(slot, '')
          const own = files.filter((file) => pending.some((item) => item.info?.id === file.id))
          if (own.length) pendingFiles.set(id, own)  // the view for the new conversation picks them up
          pendingFiles.delete(slot)
          drafts.delete(tab.id)
          onPlace({ kind: 'chat', project: draft.project, ref: id }, true)
        }
        onError(error)
      }
    } finally {
      sendLock.current = false
      if (isActive()) setSending(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, sending, live, blocked, mode, conversationId, slot, draft, pending, context, onContextUsed, onPlace, follow, onChanged, onError, canInput, load, isActive])

  // After "deny with a reason" stopped the turn, the reason becomes the next message
  useEffect(() => {
    if (!live && followup && !sending) {
      setFollowup(null)
      sendText(followup.text, followup.files)
    }
  }, [live, followup, sending, sendText])

  async function answer(ask: PermissionAsk, outcome: 'allow' | 'allow_always' | 'deny', reason?: string) {
    if (!live) return
    try {
      await api.answer(live.runId, ask.requestId, outcome, reason)
      if (outcome === 'deny' && reason) {
        setFollowup({ text: reason, files: [] })
        await api.cancel(live.runId)
      }
      if (outcome === 'allow_always' && conversationId) load(conversationId).catch(onError)
    } catch (error) {
      onError(error)
    }
  }

  function retryElsewhere(replyIndex: number) {
    const question = messages.slice(0, replyIndex).findLast((message) => message.role === 'user')
    if (!question) return
    const others = executors.filter((item) => item.id !== target?.provider && usable(item, mode))
    setRetry({ text: textOf(question), files: attachmentsOf(question), target: others.length ? { provider: others[0].id, model: others[0].models[0].id, effort: null } : null })
  }

  async function fork(messageId: string) {
    if (!conversationId) return
    try {
      const copy = await api.fork(conversationId, messageId)
      onChanged()
      shell.open({ kind: 'chat', project: copy.project, ref: copy.id }, 'tab', tab.id)
    } catch (error) {
      onError(error)
    }
  }

  const messages = detail?.messages ?? []
  const nothingUsable = executors.length > 0 && !executors.some((item) => usable(item, 'chat') || usable(item, 'code'))
  const plan = live?.blocks.find((block) => block.type === 'plan')
  const ask = live?.permissions[0]
  const liveAgent = messages.find((message) => message.id === live?.messageId)?.agent
  const maxLevel = LEVELS.indexOf(config?.approval_max ?? 'auto')
  const rules = detail?.allow_rules ?? []
  // Nothing can be sent before these are chosen, so the settings stay in view until then
  const mustChoose = !target || (mode === 'code' && !project)
  const folded = fold.folded && !mustChoose

  const controls = (
    <fieldset disabled={!!live || sending} aria-label="この会話の設定" className="flex min-w-0 flex-wrap items-center gap-1.5 disabled:opacity-60">
      <ModeToggle mode={mode} onChange={changeMode} />
      {mode === 'code' && !tab.project && (
        <ProjectPicker
          list={projects}
          value={project}
          onChange={(name) => change({ project: name, mode: 'code' })}
          onCreated={(name) => {
            void shell.refreshProjects().then(() => change({ project: name, mode: 'code' }))
          }}
        />
      )}
      <ExecutorPicker executors={executors} mode={mode} target={target} onChange={chooseTarget} onRefresh={() => shell.refreshExecutors(true)} />
      {mode === 'code' && (
        <div className="flex shrink-0 items-center gap-1.5">
          <select
            aria-label="承認"
            title="この会話での承認レベル（.env の上限まで）"
            value={approval}
            onChange={(event) => change({ approval_mode: event.target.value as ApprovalMode })}
            className="shrink-0 rounded-lg border border-border bg-bg px-2 py-1.5 text-sm"
          >
            {LEVELS.map((level, idx) => (
              <option key={level} value={level} disabled={idx > maxLevel}>{APPROVAL_LABEL[level]}</option>
            ))}
          </select>
          {rules.length > 0 && (
            <button onClick={() => change({ clear_allow_rules: true })}
              title="この会話で記憶した「常に許可」ルールを消す"
              className="shrink-0 rounded-lg border border-border px-2 py-1 text-xs text-muted hover:border-danger hover:text-danger">
              記憶を消す({rules.length})
            </button>
          )}
        </div>
      )}
      {mode === 'code' && target?.provider.startsWith('claude_code') && (
        <button onClick={() => change({ plan_mode: !planning })} aria-pressed={planning}
          title={planning ? '計画モード: 調べて計画を提示し、承認するまで編集しません。押すと通常に戻します'
            : '計画モードにする: 先に調べて計画を提示し、承認してから編集します（Claude Code）'}
          className={`shrink-0 rounded-lg border px-2 py-1.5 text-sm ${planning ? 'border-accent bg-accent/10 text-accent' : 'border-border text-muted hover:text-fg'}`}>
          計画モード{planning ? ': オン' : ''}
        </button>
      )}
    </fieldset>
  )

  return (
    <main className="flex min-h-0 min-w-0 flex-1 flex-col">
      {props.actions && createPortal(<>
        {temporary && <span className="flex shrink-0 items-center gap-1 rounded-full bg-warn/15 px-2 py-0.5 text-xs text-warn" title="アプリには保存します。エージェント側には記録やメモリを残しません">
          <Timer className="size-3" aria-hidden />一時</span>}
        {conversationId && <button onClick={() => { shell.open({ kind: 'chat', project: tab.project, ref: null }, 'tab', tab.id) }} aria-label="新しいチャットを開く" title="新しいチャットを開く"
          className="shrink-0 rounded-lg p-1.5 text-muted hover:text-fg"><MessageSquarePlus className="size-4" aria-hidden /></button>}
      </>, props.actions)}
      <div
        ref={scroller}
        onScroll={(event) => {
          const element = event.currentTarget
          stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 80
        }}
        className="scroll-stable min-h-0 flex-1 overflow-y-auto"
      >
        <div className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-6">
          {messages.length === 0 && (
            <div className="py-16 text-center text-muted">
              {nothingUsable ? (
                <p>使えるモデルがありません。.env に API キーかローカルLLMの URL を書いて再起動してください。</p>
              ) : (
                <>
                  <p className="break-words text-lg text-fg">{mode === 'code' ? (project ? `${project} で何をしますか` : 'プロジェクトを選んでください') : '何でも聞いてください'}</p>
                  {mode === 'code' && project && config?.capabilities?.includes('workflows') && (
                    <button onClick={() => shell.open({ kind: 'graph', project, ref: null }, 'tab', tab.id)}
                      className="mt-4 inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2 text-left text-sm hover:border-accent">
                      <Workflow className="size-4 shrink-0 text-accent" aria-hidden />グラフで進める
                    </button>
                  )}
                  {!conversationId && (
                    <label className="mt-4 flex items-center justify-center gap-2 text-sm" title="アプリには保存します。エージェント側には記録やメモリを残しません">
                      <input type="checkbox" checked={draft.temporary} onChange={(event) => setDraft((current) => ({ ...current, temporary: event.target.checked }))} />
                      一時チャットにする
                    </label>
                  )}
                </>
              )}
            </div>
          )}
          {messages.map((message, index) => (
            <MessageView
              key={message.id}
              message={message}
              providers={executors}
              streaming={live && live.messageId === message.id ? live : undefined}
              project={project}
              projects={projects}
              onOpenFile={(target) => shell.openFile(target, tab.id)}
              onFork={() => fork(message.id)}
              hideUsage={folded}
              onRetryElsewhere={index === messages.length - 1 && !live ? () => retryElsewhere(index) : undefined}
            />
          ))}
        </div>
      </div>

      <div className="border-t border-border bg-bg px-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3">
        {plan && plan.type === 'plan' && plan.entries.length > 0 && <PlanBar entries={plan.entries} />}
        {ask && (
          <ApprovalCard
            key={ask.requestId}
            ask={ask}
            agent={AGENT_LABEL[liveAgent ?? ''] ?? (ask.kind === 'mcp' ? 'モデル' : 'エージェント')}
            project={project}
            onAnswer={(outcome, reason) => answer(ask, outcome, reason)}
          />
        )}
        {retry && (
          <div className="mx-auto mb-2 flex max-w-3xl flex-wrap items-center gap-2 rounded-xl border border-border bg-surface px-3 py-2 text-sm">
            <span className="shrink-0">別の実行元で送り直す:</span>
            <ExecutorPicker
              executors={executors.filter((item) => item.id !== target?.provider)}
              mode={mode}
              target={retry.target}
              onChange={(next) => setRetry({ ...retry, target: next })}
              onRefresh={() => shell.refreshExecutors(true)}
            />
            <button
              disabled={!retry.target}
              onClick={() => {
                if (!retry.target) return
                chooseTarget(retry.target)
                setFollowup({ text: retry.text, files: retry.files })
                setRetry(null)
              }}
              className="rounded-lg bg-accent px-3 py-1 font-medium text-accent-fg disabled:opacity-40"
            >
              送る
            </button>
            <button onClick={() => setRetry(null)} className="text-muted">やめる</button>
          </div>
        )}
        {!folded && config?.capabilities?.includes('context') && detail && !live && !sending && <ContextPanel detail={detail} target={target} onChanged={() => load(detail.id).catch(onError)} onError={onError} />}
        {blocked && <p className="mx-auto mb-2 max-w-3xl text-center text-xs text-warn">{blocked}</p>}
        {reconnecting && <p role="status" className="mx-auto mb-2 max-w-3xl text-center text-xs text-warn">接続が切れました。再接続しています…</p>}
        {!!detail?.pending_inputs?.some((item) => item.status === 'queued') && (
          <div className="mx-auto mb-2 max-h-28 max-w-3xl overflow-y-auto rounded-xl border border-border px-3 py-2 text-sm">
            {detail.pending_inputs.filter((item) => item.status === 'queued').map((item) => (
              <div key={item.id} className="flex items-start gap-2 py-1">
                <span className="min-w-0 flex-1 whitespace-pre-wrap break-words"><span className="text-muted">終わったら送る: </span>{item.text}</span>
                <button aria-label="予約を取り消す" className="shrink-0 rounded p-1 text-muted hover:text-fg" onClick={() => {
                  if (conversationId) api.removeInput(conversationId, item.id).then((result) => {
                    if (!result.removed) onError(new Error('この予約はすでに処理されています。会話を確認してください。'))
                    return load(conversationId)
                  }).catch(onError)
                }}><X className="size-4" aria-hidden /></button>
              </div>
            ))}
          </div>
        )}
        {!folded && mcpShown.length > 0 && (
          <div className="mx-auto mb-1.5 flex max-w-3xl flex-wrap items-center gap-1.5 text-xs" aria-label="この会話で使うMCPツール">
            <Wrench className="size-3.5 text-muted" aria-hidden />
            {mcpShown.map((server) => {
              const on = !mcpOff.includes(server.id)
              return (
                <button key={server.id} aria-pressed={on} title={on ? `${server.name} を使う（押すと外す）` : `${server.name} を使わない（押すと使う）`}
                  disabled={!!live || sending}
                  onClick={() => change({ mcp_off: on ? [...mcpOff, server.id] : mcpOff.filter((id) => id !== server.id) })}
                  className={`rounded-full border px-2 py-0.5 disabled:opacity-50 ${on ? 'border-accent text-accent' : 'border-border text-muted line-through'}`}>
                  {server.name}
                </button>
              )
            })}
          </div>
        )}
        <div className={`mx-auto max-w-3xl rounded-2xl border bg-surface p-2 focus-within:border-accent ${dragging ? 'border-accent' : 'border-border'}`}
          onDragOver={(event) => {
            if (live || !event.dataTransfer.types.includes('Files')) return
            event.preventDefault()
            setDragging(true)
          }}
          onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false) }}
          onDrop={(event) => {
            setDragging(false)
            if (live || !event.dataTransfer.files.length) return
            event.preventDefault()
            addFiles(event.dataTransfer.files)
          }}>
          {context && <div className="mb-2 rounded-xl border border-accent/40 bg-accent/5 px-2.5 py-2 text-xs" aria-label="一緒に送る内容">
            <p className="flex items-center gap-2"><Sparkles className="size-3.5 shrink-0 text-accent" aria-hidden />
              <span className="min-w-0 flex-1 truncate" title={context.sourceLabel}>{context.summary} を一緒に送ります</span>
              <button onClick={onContextUsed} aria-label="一緒に送る内容を外す" title="外す" className="shrink-0 rounded p-0.5 text-muted hover:text-fg"><X className="size-3.5" aria-hidden /></button></p>
            <div className="mt-1.5 flex flex-wrap gap-1">{context.presets.map((preset) => <button key={preset.label} disabled={!target || sending || blocked !== null || !!live}
              onClick={() => { void sendText(preset.prompt, ready) }}
              className="rounded-full border border-border bg-bg px-2.5 py-1 hover:border-accent hover:text-accent disabled:opacity-40">{preset.label}</button>)}</div>
          </div>}
          {hold.recording && dictation.listening && <p role="status" className="mb-1.5 flex items-center gap-2 rounded-lg bg-danger/10 px-2 py-1 text-xs text-danger">
            <Mic className="size-3.5 animate-pulse" aria-hidden />録音中 — スペースを離すと止まります（Esc で取り消し）
          </p>}
          {pending.length > 0 && <ul className="mb-2 flex flex-wrap gap-2" aria-label="添付するファイル">
            {pending.map((item) => <li key={item.key}
              className={`flex max-w-full items-center gap-2 rounded-xl border bg-bg py-1 pl-1 pr-1.5 text-xs ${item.error ? 'border-danger' : 'border-border'}`}>
              {item.preview ? <img src={item.preview} alt="" className="size-9 shrink-0 rounded-lg object-cover" />
                : <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-raised"><FileIcon className="size-4 text-muted" aria-hidden /></span>}
              <span className="flex min-w-0 flex-col">
                <span className="max-w-[12rem] truncate" title={item.name}>{item.name}</span>
                <span className={item.error ? 'text-danger' : 'text-muted'} role={item.error ? 'alert' : undefined}>
                  {item.error ?? (item.info ? sizeLabel(item.size) : 'アップロード中…')}
                </span>
              </span>
              <button onClick={() => removeFile(item.key)} aria-label={`${item.name} を外す`} title="外す"
                className="shrink-0 rounded p-1 text-muted hover:text-fg"><X className="size-3.5" aria-hidden /></button>
            </li>)}
          </ul>}
          <div className="flex items-end gap-1 md:gap-2">
          <input ref={picker} type="file" multiple hidden onChange={(event) => {
            if (event.target.files?.length) addFiles(event.target.files)
            event.target.value = ''  // choosing the same file again still adds it
          }} />
          {fold.phone && !mustChoose && (
            <button onMouseDown={(event) => event.preventDefault() /* keeps the on-screen keyboard as it is */}
              onClick={() => fold.setFolded(!folded)} aria-expanded={!folded}
              aria-label={folded ? 'ボタンと使用量を表示' : 'ボタンと使用量を隠す'}
              title={folded && usageHigh(executor) ? '使用量が上限に近づいています' : folded ? 'ボタンと使用量を表示' : 'ボタンと使用量を隠す'}
              className={`rounded-xl p-2 ${folded && usageHigh(executor) ? 'text-warn' : folded ? 'text-muted hover:text-fg' : 'text-accent'}`}>
              <SlidersHorizontal className="size-5" aria-hidden />
            </button>
          )}
          {!folded && <button onClick={() => picker.current?.click()} disabled={!!live || sending || pending.length >= 10}
            className="rounded-xl p-2 text-muted hover:text-fg disabled:opacity-40" aria-label="ファイルを添付"
            title={live ? '応答中は添付できません' : 'ファイルを添付'}>
            <Paperclip className="size-5" aria-hidden />
          </button>}
          {!folded && <div className="relative">
            <button type="button" onClick={openPromptMenu} aria-expanded={promptMenuOpen}
              className="rounded-xl p-2 text-muted hover:text-fg" aria-label="Blueprints プロンプトを挿入" title="Blueprints プロンプトを挿入">
              <BookOpen className="size-5" aria-hidden />
            </button>
            {promptMenuOpen && (
              <div className="absolute bottom-11 left-0 z-30 max-h-[50dvh] w-72 max-w-[calc(100vw-2rem)] overflow-y-auto rounded-xl border border-border bg-bg p-1.5 shadow-lg">
                <div className="px-2 py-1 text-[11px] font-medium text-muted">Blueprints プロンプト</div>
                {prompts === null ? (
                  <p className="px-2 py-2 text-xs text-muted">読み込み中…</p>
                ) : prompts.length === 0 ? (
                  <p className="px-2 py-2 text-xs text-muted">プロンプトが見つかりません</p>
                ) : prompts.map((item) => (
                  <button key={item.id} type="button" onClick={() => {
                    setInput((cur) => cur.trim() ? `${item.content.trim()}\n\n${cur}` : item.content.trim())
                    setPromptMenuOpen(false)
                    composer.current?.focus()
                  }} className="block w-full rounded-lg px-2 py-1.5 text-left hover:bg-raised">
                    <span className="block text-xs font-medium text-fg">{item.name}</span>
                    {item.description && <span className="block truncate text-[11px] text-muted">{item.description}</span>}
                  </button>
                ))}
              </div>
            )}
          </div>}
          {!folded && ((detail?.messages?.some((m) => m.role === 'assistant')) || input.trim()) && (
            <button type="button" onClick={sendToPortfolio}
              className="rounded-xl p-2 text-muted hover:text-accent" aria-label="Portfolio 下書きへ送る" title="Portfolio 下書きへ送る">
              <ExternalLink className="size-5" aria-hidden />
            </button>
          )}
          {(!folded || dictation.listening) && <button onClick={() => dictation.toggle()} disabled={!!voiceBlocked} aria-pressed={dictation.listening}
            aria-label={dictation.listening ? '音声入力を止める' : '音声入力'}
            title={voiceBlocked ?? (dictation.listening ? '音声入力を止める（話した内容は入力欄に残ります）' : '音声入力（ブラウザの音声認識を使います）')}
            className={`rounded-xl p-2 disabled:opacity-40 ${dictation.listening ? 'animate-pulse bg-danger/10 text-danger' : 'text-muted hover:text-fg'}`}>
            {dictation.listening ? <MicOff className="size-5" aria-hidden /> : <Mic className="size-5" aria-hidden />}
          </button>}
          {dictation.listening && <select value={voiceLanguage} aria-label="音声入力の言語" title="音声入力の言語"
            onChange={(event) => { setVoiceLanguage(event.target.value); saveLanguage(event.target.value); dictation.restart() }}
            className={`mb-1.5 w-[4.5rem] shrink-0 rounded-lg border border-border bg-bg px-1 py-0.5 text-xs text-muted`}>
            {LANGUAGES.map((item) => <option key={item.code} value={item.code}>{item.label}</option>)}
          </select>}
          <textarea
            aria-label="メッセージ"
            value={input}
            ref={composer}
            onChange={(event) => {
              if (hold.isRecording()) return  // the held Space and its repeats type nothing while dictating
              dictation.cancel()
              setInput(event.target.value)
            }}
            onKeyUp={hold.onKeyUp}
            onBlur={hold.onBlur}
            onCompositionStart={hold.onBlur}
            onPaste={(event) => {
              if (live || !event.clipboardData.files.length) return
              event.preventDefault()  // a pasted screenshot becomes an attachment, not text
              addFiles(event.clipboardData.files)
            }}
            onKeyDown={(event) => {
              hold.onKeyDown(event)
              if (event.defaultPrevented) return
              // Enter sends on a keyboard; on touch screens Enter is a new line. Never while the IME is composing.
              if (event.key === 'Enter' && !event.shiftKey && !touch && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                event.preventDefault()
                if (!uploading) sendText(input.trim(), ready)
              }
            }}
            rows={Math.min(8, Math.max(1, input.split('\n').length))}
            placeholder={live && canInput ? '作業中の追加指示を入力' : !target ? '実行元とモデルを選んでください'
              : 'メッセージを入力'}
            className="max-h-60 min-h-[2.25rem] flex-1 resize-none bg-transparent px-2 py-1.5 outline-none"
          />
          {live && (
            <button onClick={() => api.cancel(live.runId).catch(onError)} className="rounded-xl bg-raised p-2" aria-label="停止" title="停止">
              <Square className="size-5" aria-hidden />
            </button>
          )}
          {(!live || canInput) && (
            <button
              onClick={() => sendText(input.trim(), ready)}
              disabled={(!input.trim() && (!!live || !ready.length)) || uploading || !target || sending || blocked !== null}
              className="rounded-xl bg-accent p-2 text-accent-fg disabled:opacity-40"
              aria-label="送信"
              title={uploading ? 'アップロードの完了を待っています' : '送信'}
            >
              <ArrowUp className="size-5" aria-hidden />
            </button>
          )}
          </div>
          {!folded && <div className="mt-1.5 border-t border-border pt-2">{controls}</div>}
        </div>
        {!folded && <UsageMeter executor={executor} />}
      </div>
    </main>
  )
}
