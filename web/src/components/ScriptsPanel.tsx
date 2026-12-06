/** Zero-token deterministic script runner: runs discovered project scripts or saved commands without LLM tokens. */
import { useCallback, useEffect, useState } from 'react'
import { BookmarkPlus, LoaderCircle, Play, RefreshCw, Sparkles, Terminal, Trash2 } from 'lucide-react'
import { api, type AiContextPack, type ProjectScripts, type ScriptRunResult } from '../api'

export default function ScriptsPanel({ project, onAskAi }: {
  project: string
  onAskAi?: (pack: AiContextPack) => void
}) {
  const [data, setData] = useState<ProjectScripts | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [customCmd, setCustomCmd] = useState('')
  const [saveName, setSaveName] = useState('')
  const [showSave, setShowSave] = useState(false)
  const [running, setRunning] = useState<string | null>(null)
  const [lastCmd, setLastCmd] = useState<string>('')
  const [result, setResult] = useState<ScriptRunResult | null>(null)

  const load = useCallback(() => {
    api.projectScripts(project).then((next) => { setData(next); setError(null) })
      .catch((caught) => setError(caught instanceof Error ? caught.message : 'スクリプト一覧を読み込めませんでした'))
  }, [project])

  useEffect(load, [load])

  async function run(command: string, label?: string) {
    if (!command.trim() || running) return
    setRunning(label || command)
    setLastCmd(command)
    setError(null)
    try {
      const res = await api.runScript(project, command, label)
      setResult(res)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '実行に失敗しました')
    } finally {
      setRunning(null)
    }
  }

  async function save(event: React.FormEvent) {
    event.preventDefault()
    if (!saveName.trim() || !customCmd.trim()) return
    try {
      await api.saveScript({ name: saveName.trim(), command: customCmd.trim(), project })
      setSaveName(''); setShowSave(false)
      load()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '保存できませんでした')
    }
  }

  async function removeSaved(id: string) {
    try {
      await api.deleteSavedScript(id)
      load()
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '削除できませんでした')
    }
  }

  function sendErrorToAi() {
    if (!result || !onAskAi) return
    const excerpt = (result.error_excerpt || result.output).slice(0, 3500)
    onAskAi({
      sourceLabel: `スクリプト失敗: ${lastCmd}`,
      project,
      mode: 'code',
      summary: `コマンド + 終了コード(${result.exit_code}) + エラー抜粋 ${excerpt.length}文字`,
      promptPrefix: `プロジェクト \`${project}\` で以下のコマンドを実行して失敗しました（exit ${result.exit_code}）。\n\n\`\`\`sh\n${lastCmd}\n\`\`\`\n\nエラー抜粋:\n\`\`\`\n${excerpt}\n\`\`\``,
      presets: [
        { label: '原因を特定して修正案を出す', prompt: 'エラーの原因を簡潔に特定し、最小限の修正案を示してください。' },
        { label: '修正を実行する', prompt: '原因を調べて修正し、再検証してください。' },
      ],
    })
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-3 text-xs">
      <div className="mb-2 flex items-center gap-2">
        <Terminal className="size-4 text-muted" aria-hidden />
        <span className="font-medium">自動化スクリプト（0トークン実行）</span>
        <button onClick={load} aria-label="スクリプト一覧を更新" className="ml-auto rounded p-1 text-muted hover:text-fg">
          <RefreshCw className="size-3.5" />
        </button>
      </div>

      {data && !data.enabled && (
        <p className="mb-2 rounded-lg border border-border bg-surface p-2 text-muted">
          スクリプト実行は無効です。`.env` の OMNI_ALLOW_TERMINAL=true と設定の「対話型端末」が必要です。
        </p>
      )}
      {error && <p role="alert" className="mb-2 rounded-lg border border-danger/40 p-2 text-danger">{error}</p>}

      <form onSubmit={(e) => { e.preventDefault(); void run(customCmd) }} className="mb-3 space-y-1.5">
        <div className="flex gap-1.5">
          <input value={customCmd} onChange={(e) => setCustomCmd(e.target.value)} aria-label="実行するコマンド"
            placeholder="コマンドを入力（例: git status, uv run pytest）"
            className="min-w-0 flex-1 rounded-lg border border-border bg-bg px-2.5 py-1.5 font-mono text-xs" />
          <button type="submit" disabled={!data?.enabled || !customCmd.trim() || !!running}
            className="flex shrink-0 items-center gap-1 rounded-lg bg-accent px-2.5 py-1.5 text-accent-fg disabled:opacity-40">
            {running ? <LoaderCircle className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}実行
          </button>
          <button type="button" onClick={() => setShowSave((v) => !v)} disabled={!customCmd.trim()} title="コマンドを保存" aria-label="コマンドを保存"
            className="rounded-lg border border-border p-1.5 text-muted hover:text-fg disabled:opacity-40">
            <BookmarkPlus className="size-3.5" />
          </button>
        </div>
        {showSave && (
          <div className="flex gap-1.5">
            <input value={saveName} onChange={(e) => setSaveName(e.target.value)} placeholder="保存名（例: テスト実行）"
              className="min-w-0 flex-1 rounded-lg border border-border bg-bg px-2 py-1" />
            <button type="button" onClick={(e) => void save(e)} className="rounded-lg border border-accent px-2.5 py-1 text-accent">保存</button>
          </div>
        )}
      </form>

      {data && data.saved.length > 0 && (
        <div className="mb-3">
          <p className="mb-1 text-muted">保存済みコマンド</p>
          <ul className="space-y-1">
            {data.saved.map((item) => (
              <li key={item.id} className="flex items-center gap-1.5 rounded-lg border border-border px-2 py-1.5">
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium">{item.name}</div>
                  <div className="truncate font-mono text-[11px] text-muted">{item.command}</div>
                </div>
                <button disabled={!data.enabled || !!running} onClick={() => void run(item.command, item.name)}
                  className="rounded bg-raised px-2 py-1 hover:text-accent disabled:opacity-40">実行</button>
                <button onClick={() => void removeSaved(item.id)} aria-label="削除" className="p-1 text-muted hover:text-danger">
                  <Trash2 className="size-3.5" />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {data && data.discovered.length > 0 && (
        <div className="mb-3">
          <p className="mb-1 text-muted">自動検出（scripts / tools / Makefile / package.json）</p>
          <ul className="space-y-1">
            {data.discovered.map((item) => (
              <li key={item.id} className="flex items-center gap-1.5 rounded-lg border border-border px-2 py-1.5">
                <div className="min-w-0 flex-1">
                  <div className="truncate font-mono">{item.name}</div>
                  <div className="text-[10px] text-muted">{item.source}</div>
                </div>
                <button disabled={!data.enabled || !!running} onClick={() => void run(item.command, item.name)}
                  className="flex shrink-0 items-center gap-1 rounded bg-raised px-2 py-1 hover:text-accent disabled:opacity-40">
                  <Play className="size-3" />実行
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {result && (
        <div className="mt-1 flex flex-col gap-1.5 rounded-xl border border-border bg-surface p-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`font-medium ${result.ok ? 'text-ok' : 'text-danger'}`}>
              {result.ok ? '成功' : result.timed_out ? 'タイムアウト' : `失敗 (exit ${result.exit_code})`}
            </span>
            <span className="text-muted">{result.duration}秒</span>
            {!result.ok && onAskAi && (
              <button onClick={sendErrorToAi} className="ml-auto flex items-center gap-1 rounded-lg bg-accent px-2 py-1 text-accent-fg">
                <Sparkles className="size-3" />失敗ログをAIへ
              </button>
            )}
          </div>
          <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-bg p-2 font-mono text-[11px]">{result.output || '（出力なし）'}</pre>
        </div>
      )}
    </div>
  )
}
