/** The bottom bar on phones: the tabs, a new tab, search and settings. */
import { Plus, Search, Settings, SquareStack } from 'lucide-react'

export default function PhoneBar({ waiting, count, onTabs, onNewTab, onSearch, onSettings }: {
  waiting: number; count: number; onTabs: () => void; onNewTab: () => void; onSearch: () => void; onSettings: (() => void) | null
}) {
  const item = 'flex flex-1 flex-col items-center gap-0.5 py-2 text-[11px] text-muted'
  return <nav aria-label="下のバー" className="flex shrink-0 items-center border-t border-border bg-surface pb-[env(safe-area-inset-bottom)]">
    <button onClick={onTabs} className={item}>
      <span className="relative"><SquareStack className="size-5" aria-hidden />
        {waiting > 0 && <span className="absolute -right-2 -top-1 min-w-4 rounded-full bg-danger px-1 text-center text-[10px] font-semibold leading-4 text-white" aria-label={`判断待ち ${waiting}件`}>{waiting}</span>}</span>
      タブ（{count}）
    </button>
    <button onClick={onSearch} className={item}><Search className="size-5" aria-hidden />検索</button>
    <button onClick={onNewTab} className={item}><Plus className="size-5" aria-hidden />新しいタブ</button>
    {onSettings && <button onClick={onSettings} className={item}><Settings className="size-5" aria-hidden />設定</button>}
  </nav>
}
