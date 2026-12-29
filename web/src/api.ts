import type { Space } from './spaces'
import type { PublicKeyCredentialCreationOptionsJSON, PublicKeyCredentialRequestOptionsJSON } from '@simplewebauthn/browser'

export type PlanEntry = { content: string; status: 'pending' | 'in_progress' | 'completed'; priority?: string }

export type ToolCall = {
  type: 'tool_call'
  id: string
  title: string
  kind: string
  status: string
  locations?: { path: string; line?: number }[]
  command?: string
  path?: string
  diff?: string
  output?: string
  note?: string
}

export type AttachmentInfo = { id: string; name: string; media_type: string; size: number; kind: 'image' | 'pdf' | 'text' | 'file' }

export type Block =
  | { type: 'text' | 'thinking' | 'user_input'; text: string }
  // In a reply: an image the model generated, with the prompt it used
  | ({ type: 'attachment'; generated?: boolean; prompt?: string } & AttachmentInfo)
  | ToolCall
  | { type: 'plan'; entries: PlanEntry[] }
  | { type: 'handover'; agent: string; count: number }

export type Usage = {
  inputTokens?: number
  outputTokens?: number
  cacheReadTokens?: number
  cacheWriteTokens?: number
  reasoningTokens?: number
  costUsd?: number
  /** The cost is by the price list, not from the service */
  costEstimated?: boolean
  /** What the automatic routing chose and why. The service may name the model more precisely in the end. */
  resolvedProvider?: string
  resolvedModel?: string
  routeReason?: string
  contextWindow?: number
  contextUsed?: number
  contextBreakdown?: { name: string; tokens: number }[]
  stopReason?: string
}

export type ApprovalMode = 'ask' | 'auto_edit' | 'auto'

export type PermissionAsk = {
  requestId: string
  tool_call_id: string
  kind: string
  title: string
  command: string | null
  paths: string[]
  diff: string | null
  outside_project: boolean
  /** kind "plan": the plan (Markdown) the agent asks to carry out */
  plan?: string | null
}

export type AppConfig = {
  capabilities?: string[]
  restart_required?: boolean
  approval_default: ApprovalMode
  approval_max: ApprovalMode
  allow_shell: boolean
  shell_deny: string[]
  outside_read?: 'mode' | 'ask' | 'deny'
  outside_write?: 'mode' | 'ask' | 'deny'
  allow_opencode_free: boolean
  allow_claude_subscription: boolean
  allow_mcp?: boolean
  allow_file_edit?: boolean
  allow_compile?: boolean
  compilers?: { typst: boolean; tex: boolean }
}

export type ErrorInfo = { code: string; message: string }

export type Me = { signed_in: boolean; registered: boolean; password: boolean; passkey_origins: string[]; passkey_id: number | null }
export type PasskeyInfo = { id: number; name: string; rp_id: string; created_at: number; last_used_at: number | null; current: boolean }

export type Message = {
  id: string
  seq: number
  role: 'user' | 'assistant'
  content: Block[]
  provider: string | null
  model: string | null
  agent: string | null
  status: 'complete' | 'streaming' | 'error' | 'cancelled' | 'interrupted'
  error: ErrorInfo | null
  usage: Usage | null
  created_at: number
}

export type Target = { provider: string; model: string; effort?: string | null }

export type Mode = 'chat' | 'code'

export type Conversation = {
  has_native_session?: boolean
  id: string
  title: string
  mode: Mode
  project: string | null
  temporary: boolean
  pinned: boolean
  hidden: boolean
  forked_from: string | null
  target: Target | null
  approval_mode: ApprovalMode | null
  /** Claude Code in Code: explore and propose; edits wait for the approved plan */
  plan_mode?: boolean
  allow_rules: { kind: string; prefix?: string; outside?: boolean; tool?: string }[]
  /** MCP servers this conversation doesn't use */
  mcp_off?: string[]
  created_at: number
  updated_at: number
  active_run: string | null
}

export type PendingInput = { id: string; run_id: string; text: string; status: 'queued' | 'returned' }
export type ContextSummary = { text: string; through_seq: number; source_chars: number; provider?: string; model?: string; usage: { inputTokens: number; outputTokens: number; costUsd?: number; costEstimated?: boolean } }
export type ConversationDetail = Conversation & { context?: ContextSummary | null; messages: Message[]; sync_error?: string | null; pending_inputs?: PendingInput[] }

export type ModelInfo = {
  id: string
  name: string
  context_window: number | null
  max_output: number | null
  vision: boolean | null
  reasoning: boolean | null
  efforts: string[]
  /** US dollars per one million tokens */
  price?: { input: number; output: number }
}

/** Something that can take a turn: a provider (API, local) or an agent (subscription CLIs, OpenCode). */
export type Executor = {
  id: string
  label: string
  /** router: the automatic routing, whose "models" are its profiles */
  kind: 'api' | 'local' | 'subscription' | 'router'
  configured: boolean
  setting: string | null
  error: ErrorInfo | null
  modes: Mode[]
  code_via: string | null
  note?: string | null
  models: ModelInfo[]
  usage?: SubscriptionUsage | null
  /** The model and effort a new conversation starts with (settings screen) */
  default?: { model: string; effort: string | null } | null
}

export type UsageWindow = {
  label: string
  usedPercent: number | null
  resetsAt: number | null
  status?: 'allowed' | 'allowed_warning' | 'rejected' | null
  at?: number | null
}
export type SubscriptionUsage = { plan: string | null; windows: UsageWindow[] }

export type Project = {
  name: string
  path: string
  git: { branch: string | null; changes: number | null } | null
  modified_at: number
}

export type TemplateOrg = {
  id: string; name: string
  themes: { id: string; name: string }[]
  templates: { id: string; name: string; theme: string; base: string; version: string; description: string }[]
}

export type BlueprintAsset = {
  id: string
  name: string
  description: string
  category: string
  defaultFilename: string
  content: string
}

export type BlueprintAssets = {
  prompts: BlueprintAsset[]
  typst: BlueprintAsset[]
}
export type ProjectList = {
  root: string
  can_create: boolean
  can_clone: boolean
  projects: Project[]
  /** Folders that only hold projects, as "work" and "work/client" */
  groups?: string[]
  max_depth?: number
}

/** A project name in a URL path: "work/client/app" keeps its slashes, each part encoded. */
export function projectPath(name: string): string {
  return name.split('/').map(encodeURIComponent).join('/')
}

export type FileEntry = { name: string; path: string; kind: 'directory' | 'file' | 'link' | 'other'; size: number }
export type FileTree = { path: string; entries: FileEntry[]; next_offset: number | null }
export type FilePreview = { path: string; size: number } & (
  | { kind: 'text'; text: string; truncated: boolean; hash?: string | null }
  | { kind: 'image'; media_type: string; too_large: boolean }
  | { kind: 'pdf'; too_large: boolean }
  | { kind: 'binary' }
)
export type SavedFile = { path: string; size: number; hash: string }
export type Diagnostic = { path: string | null; line: number | null; severity: 'error' | 'warning'; message: string }
export type CompileResult = { ok: boolean; engine: string; seconds: number; log: string; diagnostics: Diagnostic[]; has_pdf: boolean }
export type NoteSummary = { path: string; title: string; aliases: string[]; tags: string[]; headings: string[] }
export type NoteIndex = { notes: NoteSummary[]; paths: string[]; backlinks: { path: string; title: string }[]
  results: { path: string; title: string; line: number; snippet: string }[]; truncated: boolean }
export type ChangeStage = 'staged' | 'unstaged' | 'untracked'
export type GitChange = { path: string; old_path: string | null; status: string }
export type ProjectChanges = { is_git: boolean } & Record<ChangeStage, GitChange[]>
export type FileDiff = { path: string; patch: string; truncated: boolean }
export type Worktree = { name: string; source: string; title: string; branch: string; base: string; conversation_id: string; conversation: Conversation | null }
export type WorktreeResult = { changes: ProjectChanges; paths: string[]; answer: string }
export type ProjectBranches = { branches: { ref: string; name: string; remote: boolean }[]; current_ref: string | null; head: string | null }

export type OutsideLimit = 'mode' | 'ask' | 'deny'
export type PermissionValues = {
  omni_allow_native_session_changes: boolean
  omni_allow_terminal: boolean
  omni_allow_file_edit: boolean
  omni_allow_compile: boolean
  omni_approval_default: ApprovalMode
  omni_approval_max: ApprovalMode
  omni_outside_read: OutsideLimit
  omni_outside_write: OutsideLimit
  omni_allow_shell: boolean
  omni_allow_network: boolean
  omni_allow_project_create: boolean
  omni_allow_git_clone: boolean
  omni_allow_claude_subscription: boolean
  omni_allow_opencode_free: boolean
  omni_allow_agy: boolean
  omni_allow_mcp: boolean
  omni_allow_mcp_stdio: boolean
}
export type RoutingTier = 'light' | 'standard' | 'heavy'
export type MaxPrice = { prompt: number; completion: number }
export type RoutingSettings = {
  values: {
    profile: string; prefer_subscription: boolean; prefer_local: boolean
    tiers: Record<RoutingTier, { provider: string; model: string } | null>
    openrouter_sort: '' | 'price' | 'throughput' | 'latency'; openrouter_max_price: MaxPrice | null
    /** 0: no limit */
    max_cost_usd: number
  }
  limits: { openrouter_max_price: MaxPrice | null; max_cost_usd: number }
  profiles: { id: string; name: string; description: string }[]
}

export type Permissions = {
  values: PermissionValues
  limits: PermissionValues
  changed: string[]
  shell_deny_env: string[]
  shell_deny_extra: string[]
  projects_dir: string
}
export type CodexLogin = { id: string | null; code: string | null; url: string | null; error: string | null; done: boolean }
export type Accounts = {
  codex: { installed: boolean; signed_in: boolean; error: string | null; login: CodexLogin | null; kind?: string | null
    email?: string | null; plan?: string | null; workspace?: string | null; usage?: SubscriptionUsage | null }
  claude: { allowed: boolean; signed_in: boolean; error: string | null; plan?: string | null; email?: string | null
    usage?: SubscriptionUsage | null }
  agy?: { installed: boolean; allowed: boolean; signed_in: boolean; error: string | null; plan?: string | null
    usage?: SubscriptionUsage | null }
  model_defaults: Record<string, { model: string; effort: string | null }>
}
export type ServerStatus = {
  active_terminals?: number
  version: string
  python: string
  pid: number
  started_at: number
  uptime_seconds: number
  systemd: boolean
  can_restart: boolean
  restart_required: boolean
  active_runs: number
  listen: string
  public_urls: string[]
  data_dir: string
  data_bytes: number
  projects_dir: string
  projects: number
  agents: { id: string; label: string; installed: boolean; version: string | null }[]
}
export type SessionCounts = {
  conversations: number
  chat: number
  code: number
  hidden: number
  imported: { codex: number; claude: number }
  skipped: number
  active_runs: number
  confirm_word: string
}

export type McpTool = { name: string; description: string; read_only: boolean }
export type McpServer = {
  id: string
  name: string
  transport: 'stdio' | 'http'
  command: string
  args: string[]
  url: string
  env_keys: string[]
  header_keys: string[]
  enabled: boolean
  always_allow: string[]
  tools: McpTool[]
  usable: boolean
}
export type McpSettings = { allowed: boolean; allow_stdio: boolean; servers: McpServer[] }
/** A server from the form. Secrets: a string sets the value, null removes it, a missing key keeps it. */
export type McpServerInput = {
  name?: string
  transport?: 'stdio' | 'http'
  command?: string
  args?: string[]
  url?: string
  env?: Record<string, string | null>
  headers?: Record<string, string | null>
  enabled?: boolean
  always_allow?: string[]
}

export type Draft = { temporary: boolean; mode: Mode; project: string | null; approval_mode?: ApprovalMode | null; plan_mode?: boolean; mcp_off?: string[] }

/** A run across all conversations, for pending-approval badges and sidebar alerts */
export type InboxRun = { conversation_id: string; conversation_title: string; project: string | null; mode: Mode; run_id: string }
export type InboxApproval = InboxRun & {
  request_id: string; kind: string; title: string; command: string | null; paths: string[]; outside_project: boolean
  diff: string | null; plan: string | null
  workflow_id?: string; workflow_kind?: WorkflowKind; node_id?: string; place?: string; task?: number | null; gate_prompt?: string
  gate_options?: ('approve' | 'revise' | 'reject')[]
}
export type InboxGraph = { workflow_id: string; title: string; project: string }
export type Inbox = { approvals: InboxApproval[]; working: InboxRun[]; graphs: InboxGraph[] }

export type VerifyContract = { command: string; timeout: number; rubric_path?: string | null }
export type VerifyContractResponse = { enabled: boolean; contract: VerifyContract | null; suggested: VerifyContract | null }

export type GateId = 'plan_gate' | 'finish_gate'
export type AllowRule = { kind: string; prefix?: string; outside?: boolean; tool?: string }
export type WorkflowPermissions = { approval_mode: ApprovalMode; auto_approve: GateId[]; allow_rules: AllowRule[] }
export type WorkflowTurn = {
  type: 'turn'; id: string
  /** Whether the working copy was saved before it, or why not */
  checkpoint?: boolean; checkpoint_error?: string
  node_id: string; step_seq: number | null; attempt: number | null; task: number | null
  /** The viewpoint, when several reviews work at the same time */
  part?: string | null
  project: string; provider: string; model: string; status: 'running' | 'complete' | 'error' | 'cancelled'
  prompt: string; blocks: Block[]; usage: Usage | null; error: ErrorInfo | null
  decisions: { kind: string; title: string; outcome: 'allow' | 'allow_always' | 'deny'; automatic: boolean; reason: string | null }[]
  started_at: number; finished_at: number | null
}
export type WorkflowCheck = {
  type: 'check'; node_id: string; step_seq: number; attempt: number; task: number | null
  data: { ok: boolean; exit_code: number; timed_out: boolean; duration?: number; output?: string; error_excerpt?: string }
}
export type WorkflowEntry = WorkflowTurn | WorkflowCheck
export type WorkflowKind = 'verify-fix' | 'plan-code-review' | 'parallel-fanout' | 'research'
export type MissionRole = 'implementer' | 'verifier' | 'reviewer' | 'researcher'
export type MissionStatus = 'active' | 'completed' | 'archived'
export type MissionNote = { id: string; author: string; project: string | null; text: string; created_at: number }
export type MissionVerifyRecord = {
  ok: boolean; command: string | null; exit_code: number | null; timed_out: boolean
  duration?: number; error_excerpt?: string; checked_at: number
}
export type MissionConfig = {
  kind: 'verify-fix' | 'plan-code-review' | 'research'
  coder?: Target | null
  planner?: Target | null
  evaluator?: Target | null
  verifier?: Target | null
  use_worktree?: boolean
  auto_commit?: boolean
  approval_mode?: ApprovalMode | null
  auto_approve?: GateId[]
}
export type MissionAgent = {
  id: string; mission_id: string; project: string; role: MissionRole; title: string; instruction: string
  workflow_id: string | null; workflow_status: string | null; workflow_node: string | null; workflow_error: string | null
  conversation_id: string | null; conversation_messages: number; active_run: string | null
  verify_conversation_id: string | null; verify_active_run: string | null
  pending_approvals: number; last_verify: MissionVerifyRecord | null
  live_status: 'waiting_approval' | 'running' | 'complete' | 'failed' | 'paused' | 'interrupted' | 'cancelled' | 'active_chat' | 'idle'
  created_at: number; updated_at: number
}
export type Mission = {
  id: string; title: string; goal: string; contract: string; shared_notes: MissionNote[]; status: MissionStatus
  config: MissionConfig; agents: MissionAgent[]
  summary: { total: number; running: number; waiting: number; done: number; failed: number; verified_ok: number; cost_usd: number }
  created_at: number; updated_at: number
}
export type MissionCreateInput = {
  title: string; goal: string; contract?: string
  agents: { project: string; role?: MissionRole; title?: string; instruction?: string }[]
  config?: Partial<MissionConfig>
}
export type WorkflowStatus = 'pending' | 'running' | 'waiting_approval' | 'paused' | 'complete' | 'failed' | 'cancelled' | 'interrupted'
export type GraphNode = { id: string; label: string; role: 'ai' | 'human' | 'system'; description: string; loop: boolean }
export type GraphEdge = { from: string; to: string; label: string }
export type WorkflowPreset = {
  kind: WorkflowKind; name: string; description: string; best_for: string
  supports_evaluator: boolean; supports_tasks: boolean; supports_worktree: boolean; default_worktree: boolean
  /** An edge to an earlier node is a way back */
  graph: { nodes: GraphNode[]; edges: GraphEdge[] }
}
export type Verdict = 'pass' | 'revise' | 'unclear'
export type Evaluation = { verdict?: Verdict; summary?: string; issues?: unknown[]; unclear?: boolean; criteria?: { id: string; verdict: Verdict; evidence: string }[] }
export type Trial = { verdict: Verdict; summary: string; reason: string; issues: string[]; commands: string[]; steps?: string[]; tried: { what: string; result: string; ok: boolean }[] }
export type Restored = { id: string; at: number; label: string; undone: boolean; stale: boolean }
/** One per folder the graph worked in */
export type WorkflowCommit = { project: string; error?: string; commit?: string | null; subject?: string; files?: number; skipped?: string[]; already?: number }
export type WorkflowGate = {
  node_id: string; title: string; prompt: string; preview: string
  options: ('approve' | 'revise' | 'reject')[]
}
export type WorkflowStep = {
  step_seq: number; node_id: string; node_type: string; idempotency_key: string
  status: string; summary: string; result?: Record<string, unknown> | null
  usage?: Usage | null; started_at: number; finished_at?: number | null
}
export type WorkflowRun = {
  id: string; kind: WorkflowKind; title: string; project: string; conversation_id: string | null
  status: WorkflowStatus; current_node: string | null; step_seq: number
  state: Record<string, unknown>; config: Record<string, unknown>
  pending_gate: WorkflowGate | null; usage: Usage | null; error: ErrorInfo | null
  created_at: number; updated_at: number; steps: WorkflowStep[]
}
export type WorkflowCreateInput = {
  kind: WorkflowKind; project: string; title?: string; goal?: string; tasks?: string[]
  coder: Target; planner?: Target | null; evaluator?: Target | null; verifier?: Target | null
  verify_command?: string | null; verify_timeout?: number; max_attempts?: number
  max_review_rounds?: number; rubric_path?: string | null; review_parts?: boolean; max_parallel?: number; use_worktree?: boolean; auto_commit?: boolean
  approval_mode?: ApprovalMode | null; auto_approve?: GateId[]; allow_rules?: AllowRule[]; conversation_id?: string | null
}

export type SharedLogEntry = {
  id: string
  at: number
  kind: 'run' | 'script' | 'git' | 'note' | 'decision' | 'lesson'
  project: string | null
  source: string
  title: string
  summary: string
  tags: string[]
  meta: Record<string, unknown>
}
export type SharedLogResponse = { entries: SharedLogEntry[]; digest: string }

export type ProjectSearchResult = {
  files: string[]
  matches: { path: string; line: number; snippet: string }[]
  truncated: boolean
}

export type GitCommit = { hash: string; short: string; at: number; author: string; subject: string }

export type TerminalSession = { id: string; project: string; title: string; created_at: number; alive: boolean; attached: number }

export type DiscoveredScript = { id: string; name: string; command: string; source: string }
export type SavedScript = { id: string; name: string; command: string; project: string | null }
export type ProjectScripts = { enabled: boolean; discovered: DiscoveredScript[]; saved: SavedScript[] }
export type ScriptRunResult = {
  ok: boolean; exit_code: number; timed_out: boolean; duration: number
  output: string; error_excerpt: string; truncated: boolean
}

/** Compact context handed from any view into a new chat beside it to avoid wasting tokens. */
export type AiContextPack = {
  sourceLabel: string
  project: string | null
  mode: Mode
  promptPrefix: string
  /** Optional quick prompt suggestions tailored to the active view */
  presets: { label: string; prompt: string }[]
  /** Optional PNG blob (e.g., handwritten canvas or scanned PDF page) attached only when needed */
  imageBlob?: () => Promise<{ blob: Blob; name: string } | null>
  /** Human-readable token/size hint shown before sending */
  summary: string
}

const DETAIL_TEXT: Record<string, string> = {
  conversation_not_found: 'この会話は見つかりません（削除された可能性があります）',
  message_not_found: 'メッセージが見つかりません',
  project_not_found: 'プロジェクトが見つかりません',
  agent_not_installed: 'このエージェントはインストールされていません',
  provider_not_configured: 'この実行元は設定されていません',
  code_needs_agent: 'Code ではエージェントを選んでください',
  reply_in_progress: '返答の途中です。終わってから送ってください',
  run_not_found: 'この実行は終了しています',
  request_not_found: 'この承認はすでに締め切られています',
  not_signed_in: 'ログインしてください',
}

export class ApiError extends Error {
  status: number
  detail: string
  constructor(status: number, detail: string) {
    // 405, or FastAPI's bare 404 for an unknown route: the screen is newer than the running server
    const outdated = status === 405 || (status === 404 && detail === 'Not Found')
    super(outdated ? 'サーバーがこの操作に対応していません。更新後はサーバーを再起動してください。' : DETAIL_TEXT[detail] ?? detail)
    this.status = status
    this.detail = detail
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    cache: 'no-store', // Firefox answers from its cache while offline: an old state would look like the current one
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    let detail: unknown = response.statusText
    try {
      detail = (await response.json()).detail ?? detail
    } catch {
      /* not JSON */
    }
    const text = typeof detail === 'string' ? detail
      : detail && typeof detail === 'object' && 'message' in detail ? String((detail as { message: unknown }).message || JSON.stringify(detail))
      : JSON.stringify(detail)
    throw new ApiError(response.status, text)
  }
  return response.json() as Promise<T>
}

async function failure(response: Response): Promise<ApiError> {
  let detail: unknown = response.statusText
  try {
    detail = (await response.json()).detail ?? detail
  } catch {
    /* not JSON */
  }
  return new ApiError(response.status, typeof detail === 'string' ? detail : JSON.stringify(detail))
}

/** Upload one file to attach to the next message. The server decides its kind from the content. */
export async function uploadAttachment(file: Blob, name: string): Promise<AttachmentInfo> {
  const form = new FormData()
  form.append('file', file, name)
  const response = await fetch('/api/attachments', { method: 'POST', credentials: 'same-origin', body: form })
  if (!response.ok) throw await failure(response)
  return response.json() as Promise<AttachmentInfo>
}

export const attachmentUrl = (id: string, download = false) => `/api/attachments/${encodeURIComponent(id)}${download ? '?download=true' : ''}`

export const attachmentsOf = (message: { content: Block[] }): AttachmentInfo[] =>
  message.content.filter((block): block is { type: 'attachment' } & AttachmentInfo => block.type === 'attachment')

export const api = {
  compactContext: (id: string, target: Target) => request<ContextSummary>('POST', `/api/conversations/${id}/context`, target),
  compactNativeContext: (id: string, target: Target) => request<{ ok: boolean }>('POST', `/api/conversations/${id}/context/native`, target),
  clearContext: (id: string) => request<{ ok: boolean }>('DELETE', `/api/conversations/${id}/context`),
  branches: (project: string) => request<ProjectBranches>('GET', `/api/projects/${projectPath(project)}/branches`),
  worktrees: (project: string) => request<{ items: Worktree[]; can_create: boolean }>('GET', `/api/projects/${projectPath(project)}/worktrees`),
  createWorktree: (project: string, title: string, base: string) => request<Worktree>('POST', `/api/projects/${projectPath(project)}/worktrees`, { title, base }),
  worktreeResult: (project: string) => request<WorktreeResult>('GET', `/api/projects/${projectPath(project)}/worktree-result`),
  worktreeDiff: (project: string, path: string) => request<FileDiff>('GET', `/api/projects/${projectPath(project)}/worktree-diff?${new URLSearchParams({ path })}`),
  mergeWorktree: (project: string) => request<{ ok: boolean }>('POST', `/api/projects/${projectPath(project)}/worktree-merge`),
  removeWorktree: (project: string, discard = false) => request<{ ok: boolean }>('DELETE', `/api/projects/${projectPath(project)}/worktree${discard ? '?discard=true' : ''}`),
  terminal: (project: string) => request<{ enabled: boolean }>('GET', `/api/projects/${projectPath(project)}/terminal`),
  spaces: () => request<{ revision: number; spaces: Space[] }>('GET', '/api/spaces'),
  /** `revision` is the one the change is based on; 409 when another device saved a newer one */
  saveSpaces: (revision: number, spaces: Space[]) => request<{ revision: number }>('PUT', '/api/spaces', { revision, spaces }),
  me: () => request<Me>('GET', '/api/auth/me'),
  passkeyRegisterOptions: (token?: string) =>
    request<{ challenge_id: string; options: PublicKeyCredentialCreationOptionsJSON }>('POST', '/api/auth/passkey/register/options', { token: token ?? null }),
  passkeyRegisterVerify: (challengeId: string, credential: unknown, name: string) =>
    request<{ ok: boolean; id: number }>('POST', '/api/auth/passkey/register/verify', { challenge_id: challengeId, credential, name }),
  passkeyLoginOptions: () =>
    request<{ challenge_id: string; options: PublicKeyCredentialRequestOptionsJSON }>('POST', '/api/auth/passkey/login/options'),
  passkeyLoginVerify: (challengeId: string, credential: unknown) =>
    request<{ ok: boolean }>('POST', '/api/auth/passkey/login/verify', { challenge_id: challengeId, credential }),
  passkeys: () => request<PasskeyInfo[]>('GET', '/api/auth/passkeys'),
  deletePasskey: (id: number) => request<{ ok: boolean }>('DELETE', `/api/auth/passkeys/${id}`),
  login: (password: string) => request<{ ok: boolean }>('POST', '/api/auth/login', { password }),
  logout: () => request<{ ok: boolean }>('POST', '/api/auth/logout'),
  conversations: (includeHidden: boolean) =>
    request<Conversation[]>('GET', `/api/conversations?include_hidden=${includeHidden}`),
  permissions: () => request<Permissions>('GET', '/api/settings/permissions'),
  setPermissions: (changes: Record<string, unknown>) => request<Permissions>('PUT', '/api/settings/permissions', changes),
  routing: () => request<RoutingSettings>('GET', '/api/settings/routing'),
  setRouting: (changes: { [Key in keyof RoutingSettings['values']]?: RoutingSettings['values'][Key] | null }) => request<RoutingSettings>('PUT', '/api/settings/routing', changes),
  accounts: (refresh = false) => request<Accounts>('GET', `/api/settings/accounts?refresh=${refresh}`),
  codexLogin: () => request<CodexLogin>('POST', '/api/settings/accounts/codex/login'),
  codexCancelLogin: () => request<{ ok: boolean }>('DELETE', '/api/settings/accounts/codex/login'),
  codexLogout: () => request<{ ok: boolean }>('POST', '/api/settings/accounts/codex/logout'),
  setModelDefault: (executor: string, model: string | null, effort: string | null) =>
    request<Accounts['model_defaults']>('PUT', '/api/settings/model-defaults', { executor, model, effort }),
  server: () => request<ServerStatus>('GET', '/api/settings/server'),
  restartServer: () => request<{ ok: boolean; started_at: number }>('POST', '/api/settings/server/restart'),
  health: () => request<{ status: string; version: string }>('GET', '/api/health'),
  sessionCounts: () => request<SessionCounts>('GET', '/api/settings/sessions'),
  deleteAllConversations: (confirm: string) =>
    request<{ deleted: number }>('POST', '/api/settings/conversations/delete-all', { confirm }),
  mcp: () => request<McpSettings>('GET', '/api/settings/mcp'),
  addMcp: (server: McpServerInput) => request<McpSettings>('POST', '/api/settings/mcp', server),
  changeMcp: (id: string, server: McpServerInput) => request<McpSettings>('PUT', `/api/settings/mcp/${encodeURIComponent(id)}`, server),
  removeMcp: (id: string) => request<McpSettings>('DELETE', `/api/settings/mcp/${encodeURIComponent(id)}`),
  inspectMcp: (id: string) => request<{ ok: boolean; error: string | null; tools: McpTool[] }>('POST', `/api/settings/mcp/${encodeURIComponent(id)}/inspect`),
  discoverSessions: () => request<{ added: number; errors: string[] }>('POST', '/api/sessions/discover'),
  conversation: (id: string) => request<ConversationDetail>('GET', `/api/conversations/${id}`),
  create: (draft: Draft) => request<Conversation>('POST', '/api/conversations', draft),
  update: (id: string, patch: Partial<Pick<Conversation, 'title' | 'pinned' | 'hidden' | 'temporary' | 'mode' | 'approval_mode' | 'plan_mode' | 'mcp_off'>> & { project?: string; clear_allow_rules?: boolean }) =>
    request<Conversation>('PATCH', `/api/conversations/${id}`, patch),
  remove: (id: string, native = false) => request<{ ok: boolean }>('DELETE', `/api/conversations/${id}?native=${native}`),
  fork: (id: string, messageId?: string) =>
    request<Conversation>('POST', `/api/conversations/${id}/fork`, { message_id: messageId ?? null }),
  reorder: (ids: string[]) => request<{ ok: boolean }>('PUT', '/api/conversations/order', { ids }),
  send: (id: string, body: { text: string; provider: string; model: string; effort?: string | null; attachments?: string[] }) =>
    request<{ run_id: string; user_message: Message; assistant_message: Message }>(
      'POST', `/api/conversations/${id}/messages`, body),
  cancel: (runId: string) => request<{ cancelled: boolean }>('POST', `/api/runs/${runId}/cancel`),
  input: (runId: string, id: string, text: string) =>
    request<{ id: string; status: 'delivered' | 'queued' | 'returned' }>('POST', `/api/runs/${runId}/input`, { id, text }),
  removeInput: (conversationId: string, id: string) =>
    request<{ ok: boolean; removed: boolean }>('DELETE', `/api/conversations/${conversationId}/inputs/${id}`),
  answer: (runId: string, requestId: string, outcome: 'allow' | 'allow_always' | 'deny', message?: string) =>
    request<{ ok: boolean }>('POST', `/api/runs/${runId}/permissions/${requestId}`, { outcome, message: message ?? null }),
  config: () => request<AppConfig>('GET', '/api/config'),
  inbox: () => request<Inbox>('GET', '/api/inbox'),
  executors: (refresh = false) => request<Executor[]>('GET', `/api/executors?refresh=${refresh}`),
  projects: () => request<ProjectList>('GET', '/api/projects'),
  files: (project: string, path = '', offset = 0, showHidden = true) => request<FileTree>('GET',
    `/api/projects/${projectPath(project)}/files?${new URLSearchParams({ path, offset: String(offset), show_hidden: String(showHidden) })}`),
  file: (project: string, path: string) => request<FilePreview>('GET',
    `/api/projects/${projectPath(project)}/file?${new URLSearchParams({ path })}`),
  /** The whole file (up to the editor's limit) with the hash a save must send back */
  fileFull: (project: string, path: string) => request<FilePreview>('GET',
    `/api/projects/${projectPath(project)}/file?${new URLSearchParams({ path, full: 'true' })}`),
  saveFile: (project: string, path: string, text: string, baseHash: string | null, create = false) => request<SavedFile>('PUT',
    `/api/projects/${projectPath(project)}/file`, { path, text, base_hash: baseHash, create }),
  /** A folder with content needs `expected`: the entry count from folderSummary that the user confirmed */
  deleteFile: (project: string, path: string, expected?: number) => request<{ path: string }>('DELETE',
    `/api/projects/${projectPath(project)}/file?${new URLSearchParams(expected === undefined ? { path } : { path, recursive: 'true', expected: String(expected) })}`),
  folderSummary: (project: string, path: string) => request<{ path: string; files: number; folders: number; size: number }>('GET',
    `/api/projects/${projectPath(project)}/folder?${new URLSearchParams({ path })}`),
  makeFolder: (project: string, path: string) => request<{ path: string }>('POST', `/api/projects/${projectPath(project)}/folder`, { path }),
  moveFile: (project: string, path: string, to: string) => request<{ path: string }>('POST', `/api/projects/${projectPath(project)}/move`, { path, to }),
  imageUrl: (project: string, path: string, version: number) =>
    `/api/projects/${projectPath(project)}/image?${new URLSearchParams({ path, v: String(version) })}`,
  changes: (project: string) => request<ProjectChanges>('GET', `/api/projects/${projectPath(project)}/changes`),
  diff: (project: string, path: string, stage: ChangeStage) => request<FileDiff>('GET',
    `/api/projects/${projectPath(project)}/diff?${new URLSearchParams({ path, stage })}`),
  compile: (project: string, path: string) => request<CompileResult>('POST', `/api/projects/${projectPath(project)}/compile`, { path }),
  /** A PDF of the project, or the last build of a .typ / .tex document */
  pdfUrl: (project: string, path: string, version: number) =>
    `/api/projects/${projectPath(project)}/pdf?${new URLSearchParams({ path, v: String(version) })}`,
  notes: (project: string, path: string, q: string) => request<NoteIndex>('GET',
    `/api/projects/${projectPath(project)}/notes?${new URLSearchParams({ path, q })}`),
  templates: () => request<TemplateOrg[]>('GET', '/api/projects/templates'),
  blueprints: () => request<BlueprintAssets>('GET', '/api/projects/blueprints'),
  createProject: (body: { choice?: { org: string; template: string; theme: string; version: string }; name: string; git_init: boolean; readme: boolean; gitignore: boolean }) =>
    request<{ name: string }>('POST', '/api/projects', body),
  cloneProject: (body: { url: string; name?: string }) => request<{ name: string }>('POST', '/api/projects/clone', body),
  uploadProjectFile: async (project: string, file: Blob, name: string, folder = '', overwrite = false): Promise<SavedFile> => {
    const form = new FormData()
    form.append('file', file, name)
    form.append('folder', folder)
    form.append('overwrite', String(overwrite))
    const response = await fetch(`/api/projects/${projectPath(project)}/upload`, { method: 'POST', credentials: 'same-origin', body: form })
    if (!response.ok) throw await failure(response)
    return response.json() as Promise<SavedFile>
  },
  downloadUrl: (project: string, path: string) =>
    `/api/projects/${projectPath(project)}/download?${new URLSearchParams({ path })}`,
  copyFile: (project: string, path: string, to: string) =>
    request<SavedFile>('POST', `/api/projects/${projectPath(project)}/copy`, { path, to }),
  searchProject: (project: string, q: string, mode: 'all' | 'name' | 'content' = 'all', showHidden = false) =>
    request<ProjectSearchResult>('GET', `/api/projects/${projectPath(project)}/search?${new URLSearchParams({ q, mode, show_hidden: String(showHidden) })}`),
  pdfPageText: (project: string, path: string, page: number) =>
    request<{ path: string; page: number; text: string }>('GET', `/api/projects/${projectPath(project)}/pdf-page?${new URLSearchParams({ path, page: String(page), fmt: 'text' })}`),
  pdfPagePngUrl: (project: string, path: string, page: number, dpi = 144) =>
    `/api/projects/${projectPath(project)}/pdf-page?${new URLSearchParams({ path, page: String(page), fmt: 'png', dpi: String(dpi) })}`,
  gitInit: (project: string, gitignore = true, initial_commit = true) =>
    request<{ initialized: boolean; is_git: boolean }>('POST', `/api/projects/${projectPath(project)}/git/init`, { gitignore, initial_commit }),
  gitLog: (project: string, limit = 20) =>
    request<{ is_git: boolean; commits: GitCommit[] }>('GET', `/api/projects/${projectPath(project)}/git/log?limit=${limit}`),
  gitStage: (project: string, paths: string[] | null = null) =>
    request<ProjectChanges>('POST', `/api/projects/${projectPath(project)}/git/stage`, { paths }),
  gitUnstage: (project: string, paths: string[] | null = null) =>
    request<ProjectChanges>('POST', `/api/projects/${projectPath(project)}/git/unstage`, { paths }),
  gitCommit: (project: string, message: string) =>
    request<{ ok: boolean; short: string; subject: string; files: number }>('POST', `/api/projects/${projectPath(project)}/git/commit`, { message }),
  gitRestore: (project: string, path: string) =>
    request<ProjectChanges>('POST', `/api/projects/${projectPath(project)}/git/restore`, { path }),
  sharedLog: (params: { project?: string; kind?: string; q?: string; limit?: number; max_chars?: number } = {}) => {
    const query = new URLSearchParams()
    if (params.project) query.set('project', params.project)
    if (params.kind) query.set('kind', params.kind)
    if (params.q) query.set('q', params.q)
    if (params.limit) query.set('limit', String(params.limit))
    if (params.max_chars) query.set('max_chars', String(params.max_chars))
    return request<SharedLogResponse>('GET', `/api/shared-log?${query}`)
  },
  addSharedLog: (body: { kind: 'note' | 'decision' | 'lesson'; title: string; summary?: string; project?: string | null; tags?: string[] }) =>
    request<SharedLogEntry>('POST', '/api/shared-log', body),
  deleteSharedLog: (id: string) => request<{ ok: boolean }>('DELETE', `/api/shared-log/${encodeURIComponent(id)}`),
  terminals: (project: string) => request<{ enabled: boolean; sessions: TerminalSession[] }>('GET', `/api/projects/${projectPath(project)}/terminals`),
  createTerminal: (project: string, title?: string) =>
    request<TerminalSession>('POST', `/api/projects/${projectPath(project)}/terminals`, { title: title ?? null }),
  deleteTerminal: (project: string, sessionId: string) =>
    request<{ ok: boolean }>('DELETE', `/api/projects/${projectPath(project)}/terminals/${encodeURIComponent(sessionId)}`),
  projectScripts: (project: string) => request<ProjectScripts>('GET', `/api/projects/${projectPath(project)}/scripts`),
  runScript: (project: string, command: string, label?: string, timeout = 60) =>
    request<ScriptRunResult>('POST', `/api/projects/${projectPath(project)}/scripts/run`, { command, label: label ?? null, timeout }),
  savedScripts: () => request<{ saved: SavedScript[] }>('GET', '/api/scripts/saved'),
  saveScript: (body: { name: string; command: string; project?: string | null }) =>
    request<SavedScript>('POST', '/api/scripts/saved', body),
  deleteSavedScript: (id: string) => request<{ ok: boolean }>('DELETE', `/api/scripts/saved/${encodeURIComponent(id)}`),
  verifyContract: (project: string) =>
    request<VerifyContractResponse>('GET', `/api/projects/${projectPath(project)}/verify-contract`),
  saveVerifyContract: (project: string, body: { command: string | null; timeout?: number; rubric_path?: string | null }) =>
    request<{ contract: VerifyContract | null }>('PUT', `/api/projects/${projectPath(project)}/verify-contract`, body),
  workflowPresets: () => request<{ presets: WorkflowPreset[] }>('GET', '/api/workflows/presets'),
  workflows: (project?: string) => {
    const query = project ? `?${new URLSearchParams({ project })}` : ''
    return request<{ workflows: WorkflowRun[] }>('GET', `/api/workflows${query}`)
  },
  workflow: (id: string) => request<WorkflowRun>('GET', `/api/workflows/${encodeURIComponent(id)}`),
  createWorkflow: (body: WorkflowCreateInput) => request<WorkflowRun>('POST', '/api/workflows', body),
  answerWorkflowGate: (id: string, decision: 'approve' | 'revise' | 'reject', comment = '') =>
    request<WorkflowRun>('POST', `/api/workflows/${encodeURIComponent(id)}/gate`, { decision, comment }),
  restoreCopy: (id: string, body: { project: string; checkpoint: string; label?: string }) => request<WorkflowRun>('POST', `/api/workflows/${encodeURIComponent(id)}/restore`, body),
  workflowOutput: (id: string) => request<{ entries: WorkflowEntry[] }>('GET', `/api/workflows/${encodeURIComponent(id)}/output`),
  setWorkflowPermissions: (id: string, value: WorkflowPermissions) => request<WorkflowRun>('PUT', `/api/workflows/${encodeURIComponent(id)}/permissions`, value),
  answerWorkflowPermission: (id: string, requestId: string, outcome: 'allow' | 'allow_always' | 'deny', message?: string) =>
    request<{ ok: boolean }>('POST', `/api/workflows/${encodeURIComponent(id)}/permissions/${requestId}`, { outcome, message: message ?? null }),
  resumeWorkflow: (id: string) => request<WorkflowRun>('POST', `/api/workflows/${encodeURIComponent(id)}/resume`),
  cancelWorkflow: (id: string) => request<{ cancelled: boolean }>('POST', `/api/workflows/${encodeURIComponent(id)}/cancel`),
  openWorkflowSubagent: (id: string, body: { role?: 'implementer' | 'verifier' | 'reviewer'; node_id?: string | null; message?: string; target?: Target | null }) =>
    request<{ conversation_id: string; project: string; prompt: string; started: boolean }>('POST', `/api/workflows/${encodeURIComponent(id)}/subagent`, body),
  deleteWorkflow: (id: string) => request<{ ok: boolean }>('DELETE', `/api/workflows/${encodeURIComponent(id)}`),
  workflowEventsUrl: (id: string) => `/api/workflows/${encodeURIComponent(id)}/events`,
  missions: () => request<{ missions: Mission[] }>('GET', '/api/missions'),
  mission: (id: string) => request<Mission>('GET', `/api/missions/${encodeURIComponent(id)}`),
  createMission: (body: MissionCreateInput) => request<Mission>('POST', '/api/missions', body),
  updateMission: (id: string, body: Partial<{ title: string; goal: string; contract: string; status: MissionStatus; config: Partial<MissionConfig> }>) =>
    request<Mission>('PATCH', `/api/missions/${encodeURIComponent(id)}`, body),
  deleteMission: (id: string) => request<{ ok: boolean }>('DELETE', `/api/missions/${encodeURIComponent(id)}`),
  addMissionAgent: (missionId: string, body: { project: string; role?: MissionRole; title?: string; instruction?: string }) =>
    request<Mission>('POST', `/api/missions/${encodeURIComponent(missionId)}/agents`, body),
  updateMissionAgent: (missionId: string, agentId: string, body: Partial<{ role: MissionRole; title: string; instruction: string }>) =>
    request<Mission>('PATCH', `/api/missions/${encodeURIComponent(missionId)}/agents/${encodeURIComponent(agentId)}`, body),
  deleteMissionAgent: (missionId: string, agentId: string) =>
    request<Mission>('DELETE', `/api/missions/${encodeURIComponent(missionId)}/agents/${encodeURIComponent(agentId)}`),
  missionAgentChat: (missionId: string, agentId: string, body: { message?: string; target?: Target | null; fresh?: boolean }) =>
    request<{ mission: Mission; agent: MissionAgent; conversation_id: string; active_run: string | null; delivery: string }>(
      'POST', `/api/missions/${encodeURIComponent(missionId)}/agents/${encodeURIComponent(agentId)}/chat`, body),
  launchMissionAgent: (missionId: string, agentId: string, body: Record<string, unknown> = {}) =>
    request<{ mission: Mission; workflow: WorkflowRun }>(
      'POST', `/api/missions/${encodeURIComponent(missionId)}/agents/${encodeURIComponent(agentId)}/launch`, body),
  launchAllMissionAgents: (missionId: string) =>
    request<{ mission: Mission; started: { agent_id: string; project: string; workflow_id: string }[]; skipped: { agent_id: string; project: string; reason: string }[]; errors: { agent_id: string; project: string; error: string }[] }>(
      'POST', `/api/missions/${encodeURIComponent(missionId)}/launch-all`),
  verifyMissionAgent: (missionId: string, agentId: string, body: { command?: string | null; timeout?: number; spawn_reviewer?: boolean; reviewer_target?: Target | null; note?: string } = {}) =>
    request<{ mission: Mission; verify: MissionVerifyRecord; verify_conversation_id: string | null; review_started: boolean }>(
      'POST', `/api/missions/${encodeURIComponent(missionId)}/agents/${encodeURIComponent(agentId)}/verify`, body),
  verifyAllMissionAgents: (missionId: string) =>
    request<{ mission: Mission; results: (MissionVerifyRecord & { agent_id: string; project: string })[] }>(
      'POST', `/api/missions/${encodeURIComponent(missionId)}/verify-all`),
  addMissionNote: (missionId: string, body: { text: string; project?: string | null; author?: string; broadcast?: boolean }) =>
    request<{ mission: Mission; note: MissionNote; broadcasted: { conversation_id: string; status: string }[] }>(
      'POST', `/api/missions/${encodeURIComponent(missionId)}/notes`, body),
  cancelAllMission: (missionId: string) =>
    request<{ mission: Mission; cancelled_workflows: number; cancelled_runs: number }>(
      'POST', `/api/missions/${encodeURIComponent(missionId)}/cancel-all`),
}

export const errorText: Record<string, string> = {
  auth: '認証に失敗しました。.env のキーを確認してください',
  not_found: 'モデルが見つかりません',
  rate_limit: '利用上限に達しました',
  overloaded: 'サービスが混み合っています',
  bad_request: 'リクエストが受け付けられませんでした',
  network: '接続できませんでした',
  refused: '応答が拒否されました',
  budget_exceeded: '安全上限に達したため停止しました',
  internal: 'アプリ内でエラーが起きました',
  unknown: 'エラーが起きました',
}

/**
 * Text blocks are separate only when something else (a tool call, thinking) came between them, so they are
 * separate paragraphs: joined with a blank line, or "前の文## 見出し" would lose its heading (same as omniws/history.py).
 */
export function joinText(parts: string[]): string {
  let out = ''
  for (const part of parts) {
    if (!part) continue
    if (out) {
      const trailing = out.length - out.replace(/\n+$/, '').length
      const leading = part.length - part.replace(/^\n+/, '').length
      out += '\n'.repeat(Math.max(0, 2 - trailing - leading))
    }
    out += part
  }
  return out
}

export function textOf(message: Message | { content: Block[] }): string {
  return joinText(message.content.map((block) => (block.type === 'text' ? block.text : '')))
}
