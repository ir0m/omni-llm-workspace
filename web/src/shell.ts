/** What every view gets from the shell around it: shared data, and ways to move around. */
import type { AiContextPack, AppConfig, Conversation, Executor, InboxApproval, ProjectList } from './api'
import type { DocsTarget } from './fileLinks'
import type { Place } from './spaces'

export type How = 'here' | 'tab' | 'beside'

export type Shell = {
  conversations: Conversation[]
  projects: ProjectList | null
  executors: Executor[]
  config: AppConfig | null
  approvals: InboxApproval[]
  /** `from` is the tab asking; false when the user kept unsaved edits instead of leaving them */
  open: (place: Place, how: How, from?: string) => boolean
  openFile: (target: DocsTarget, from?: string) => void
  /** A new chat beside `from`, with a part of what is on its screen attached */
  askAi: (pack: AiContextPack, from: string) => void
  /** Tabs of a deleted conversation go back to the search page */
  forgetConversation: (id: string) => void
  refreshConversations: () => void
  refreshProjects: () => Promise<void>
  refreshExecutors: (force?: boolean) => void
  refreshInbox: () => void
  /** Look for conversations started in the CLIs themselves; null when the server can't */
  discover: (() => void) | null
  discovering: boolean
  openSettings: (() => void) | null
  onError: (error: unknown) => void
  /** Says for a moment what was done, with a way to take it back */
  notify: (text: string, undo?: () => void) => void
}
