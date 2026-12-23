/** Conversations as rows with their menu (rename, pin, order, hide, fork, delete). */
import { useState } from 'react'
import { ArrowDown, ArrowUp, Eye, EyeOff, FolderMinus, GitBranch, MoreHorizontal, Pencil, Pin, PinOff, SquarePlus, Timer, Trash2 } from 'lucide-react'
import { api, type Conversation } from '../api'
import type { How, Shell } from '../shell'
import { below, Menu, MenuItem, MenuLine, shortName, type Point } from './ui'

export const chatPlace = (item: Pick<Conversation, 'id' | 'project'>) => ({ kind: 'chat' as const, project: item.project, ref: item.id })

const day = (at: number) => {
  const date = new Date(at)
  const today = new Date()
  return date.toDateString() === today.toDateString() ? date.toLocaleTimeString('ja-JP', { hour: '2-digit', minute: '2-digit' })
    : date.toLocaleDateString('ja-JP', date.getFullYear() === today.getFullYear() ? { month: 'numeric', day: 'numeric' } : { year: 'numeric', month: 'numeric', day: 'numeric' })
}

export default function ChatList({ items, shell, showProject = false, ordered = false, onOpen }: {
  items: Conversation[]; shell: Shell; showProject?: boolean
  /** The rows are in the user's own order, so they can be moved */
  ordered?: boolean
  onOpen: (item: Conversation, how: How) => void
}) {
  return <ul>
    {items.map((item, index) => <Row key={item.id} item={item} shell={shell} showProject={showProject} onOpen={(how) => onOpen(item, how)}
      onMove={ordered ? (delta) => {
        const ids = items.map((entry) => entry.id)
        const to = index + delta
        if (to < 0 || to >= ids.length) return
        ids.splice(to, 0, ...ids.splice(index, 1))
        api.reorder(ids).then(shell.refreshConversations).catch(shell.onError)
      } : undefined} />)}
  </ul>
}

function Row({ item, shell, showProject, onOpen, onMove }: {
  item: Conversation; shell: Shell; showProject: boolean; onOpen: (how: How) => void; onMove?: (delta: number) => void
}) {
  const [menu, setMenu] = useState<Point | null>(null)
  const [renaming, setRenaming] = useState(false)
  const [title, setTitle] = useState(item.title)
  const name = item.title || '無題'
  const waiting = shell.approvals.some((ask) => !ask.workflow_id && ask.conversation_id === item.id)

  function act(run: () => Promise<unknown>, after?: () => void) {
    setMenu(null)
    run().then(() => { after?.(); shell.refreshConversations() }).catch(shell.onError)
  }
  function rename() {
    if (!renaming) return
    setRenaming(false)
    const next = title.trim()
    if (next && next !== item.title) act(() => api.update(item.id, { title: next }))
  }
  function remove(native: boolean) {
    const question = native
      ? `「${name}」と関連するCodex・Claude Codeの元セッションも削除します。Codexが生成した子セッションも対象です。元に戻せません。続けますか？`
      : `「${name}」を削除しますか？元に戻せません`
    if (window.confirm(question)) act(() => api.remove(item.id, native), () => shell.forgetConversation(item.id))
    else setMenu(null)
  }

  return <li className={`group flex items-center rounded-lg hover:bg-raised/60 ${item.hidden ? 'opacity-60' : ''}`}
    onContextMenu={(event) => { if (!renaming) { event.preventDefault(); setMenu({ x: event.clientX, y: event.clientY }) } }}>
    {renaming ? <input autoFocus aria-label="会話の名前" value={title} onChange={(event) => setTitle(event.target.value)} onBlur={rename}
      onKeyDown={(event) => {
        event.stopPropagation()
        if (event.key === 'Enter' && !event.nativeEvent.isComposing && event.keyCode !== 229) rename()
        if (event.key === 'Escape') setRenaming(false)
      }}
      className="m-1 w-full rounded border border-accent bg-bg px-2 py-1 text-sm outline-none" />
      : <button data-row onClick={(event) => onOpen(event.ctrlKey || event.metaKey ? 'tab' : 'here')} onAuxClick={(event) => { if (event.button === 1) onOpen('tab') }}
        title={name} className="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm">
        {item.pinned && <Pin className="size-3.5 shrink-0 text-muted" aria-label="ピン留め" />}
        {item.temporary && <Timer className="size-3.5 shrink-0 text-warn" aria-label="一時" />}
        <span className="min-w-0 truncate">{name}</span>
        {item.active_run && <span className={`size-2 shrink-0 animate-pulse rounded-full ${waiting ? 'bg-warn' : 'bg-accent'}`} aria-label={waiting ? '承認待ち' : '応答中'} />}
        <span className="ml-auto flex shrink-0 items-center gap-2 pl-2 text-xs text-muted">
          {showProject && item.project && <span className="max-w-32 truncate">{shortName(item.project)}</span>}
          <time>{day(item.updated_at)}</time>
        </span>
      </button>}
    {!renaming && <button onClick={(event) => setMenu(below(event.currentTarget))} aria-label={`「${name}」の操作`}
      className={`mr-1 shrink-0 rounded p-1.5 text-muted hover:text-fg focus-visible:opacity-100 ${menu ? '' : 'md:opacity-0 md:group-hover:opacity-100'}`}>
      <MoreHorizontal className="size-4" aria-hidden />
    </button>}
    {menu && <Menu at={menu} label={`「${name}」の操作`} onClose={() => setMenu(null)}>
      <MenuItem icon={SquarePlus} label="新しいタブで開く" onClick={() => { setMenu(null); onOpen('tab') }} />
      <MenuItem icon={Pencil} label="名前を変更" onClick={() => { setMenu(null); setTitle(item.title); setRenaming(true) }} />
      <MenuItem icon={item.pinned ? PinOff : Pin} label={item.pinned ? 'ピン留めを外す' : 'ピン留め'} onClick={() => act(() => api.update(item.id, { pinned: !item.pinned }))} />
      {onMove && <MenuItem icon={ArrowUp} label="上へ移動" onClick={() => { setMenu(null); onMove(-1) }} />}
      {onMove && <MenuItem icon={ArrowDown} label="下へ移動" onClick={() => { setMenu(null); onMove(1) }} />}
      <MenuItem icon={item.hidden ? Eye : EyeOff} label={item.hidden ? '表示する' : '非表示にする'} onClick={() => act(() => api.update(item.id, { hidden: !item.hidden }))} />
      {item.project && <MenuItem icon={FolderMinus} label="プロジェクトから外す" onClick={() => act(() => api.update(item.id, { project: '' }))} />}
      <MenuItem icon={GitBranch} label="分岐" onClick={() => act(async () => { const copy = await api.fork(item.id); shell.open(chatPlace(copy), 'tab') })} />
      <MenuLine />
      {shell.config?.capabilities?.includes('native_session_actions') && item.has_native_session
        && <MenuItem icon={Trash2} label="CLI側も削除" danger onClick={() => remove(true)} />}
      <MenuItem icon={Trash2} label="アプリ内のみ削除" danger onClick={() => remove(false)} />
    </Menu>}
  </li>
}
