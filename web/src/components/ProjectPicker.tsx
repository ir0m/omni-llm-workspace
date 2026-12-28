import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useBackClose } from '../backClose'
import { ChevronDown, Download, Folder, FolderOpen, FolderPlus, X } from 'lucide-react'
import { api, ApiError, type ProjectList, type TemplateOrg } from '../api'

function GitState({ git }: { git: ProjectList['projects'][number]['git'] }) {
  if (!git) return <span className="text-muted">gitなし</span>
  return (
    <span className="text-muted">
      {git.branch ?? '—'}
      {git.changes ? ` · 変更${git.changes}` : ''}
    </span>
  )
}

type Row = { kind: 'folder'; path: string; name: string; depth: number }
  | { kind: 'project'; project: ProjectList['projects'][number]; name: string; depth: number }

/** The server lists nested projects depth-first ("top", "work/a/app", "work/a/site"): a header row per folder. */
function treeRows(projects: ProjectList['projects']): Row[] {
  const rows: Row[] = []
  let previous: string[] = []
  for (const project of projects) {
    const parts = project.name.split('/')
    const folders = parts.slice(0, -1)
    let same = 0
    while (same < folders.length && same < previous.length && folders[same] === previous[same]) same += 1
    for (let depth = same; depth < folders.length; depth += 1) {
      rows.push({ kind: 'folder', path: folders.slice(0, depth + 1).join('/'), name: folders[depth], depth })
    }
    rows.push({ kind: 'project', project, name: parts[parts.length - 1], depth: folders.length })
    previous = folders
  }
  return rows
}

export default function ProjectPicker({ list, value, onChange, onCreated }: {
  list: ProjectList | null
  value: string | null
  onChange: (name: string) => void
  onCreated: (name: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [position, setPosition] = useState<React.CSSProperties>({ left: 0, top: 0 })
  const [dialog, setDialog] = useState<'create' | 'clone' | null>(null)
  useBackClose(dialog !== null, () => setDialog(null))
  const button = useRef<HTMLButtonElement>(null)

  function toggle() {
    // The menu is fixed to the viewport so a scrolling header row can't clip it
    const rect = button.current?.getBoundingClientRect()
    const left = rect ? Math.max(8, Math.min(rect.left, window.innerWidth - 296)) : 8
    // It opens upward from the lower half of the screen (the message field is at the bottom)
    if (rect) setPosition(rect.top > window.innerHeight / 2 ? { left, bottom: window.innerHeight - rect.top + 4 } : { left, top: rect.bottom + 4 })
    setOpen((state) => !state)
  }
  const current = list?.projects.find((project) => project.name === value)

  return (
    <div className="relative shrink-0">
      <button
        ref={button}
        onClick={toggle}
        className={`flex max-w-48 shrink-0 items-center gap-1.5 rounded-lg border px-2 py-1.5 text-sm ${value ? 'border-border' : 'border-warn text-warn'}`}
        aria-label="プロジェクト"
      >
        <Folder className="size-4 shrink-0" aria-hidden />
        <span className="truncate" title={value ?? undefined}>{value ? value.split('/').pop() : 'プロジェクトを選択'}</span>
        <ChevronDown className="size-3.5 shrink-0" aria-hidden />
      </button>
      {value && !current && list && <span className="sr-only">フォルダが見つかりません</span>}
      {open && (
        <>
          <div className="fixed inset-0 z-40" onClick={() => setOpen(false)} aria-hidden />
          <div style={position} className="fixed z-50 w-72 rounded-lg border border-border bg-bg py-1 text-sm shadow-lg">
            <div className="max-h-72 overflow-y-auto">
              {list?.projects.length === 0 && <p className="px-3 py-2 text-muted">{list.root} にフォルダがありません</p>}
              {list && treeRows(list.projects).map((row) => row.kind === 'folder' ? (
                <div key={`folder:${row.path}`} title={row.path} style={{ paddingLeft: `${0.75 + row.depth}rem` }}
                  className="flex items-center gap-2 py-1 pr-3 text-xs text-muted">
                  <FolderOpen className="size-3.5 shrink-0" aria-hidden />
                  <span className="truncate">{row.name}</span>
                </div>
              ) : (
                <button
                  key={row.project.name}
                  onClick={() => { setOpen(false); onChange(row.project.name) }}
                  title={row.project.name}
                  style={{ paddingLeft: `${0.75 + row.depth}rem` }}
                  className={`flex w-full items-center gap-2 py-1.5 pr-3 text-left hover:bg-raised ${row.project.name === value ? 'bg-raised' : ''}`}
                >
                  <Folder className="size-4 shrink-0 text-muted" aria-hidden />
                  <span className="truncate">{row.name}</span>
                  <span className="ml-auto shrink-0 text-xs"><GitState git={row.project.git} /></span>
                </button>
              ))}
            </div>
            {(list?.can_create || list?.can_clone) && <div className="my-1 border-t border-border" />}
            {list?.can_create && (
              <button onClick={() => { setOpen(false); setDialog('create') }} className="flex w-full items-center gap-2 px-3 py-1.5 hover:bg-raised">
                <FolderPlus className="size-4" aria-hidden /> 新しいプロジェクト
              </button>
            )}
            {list?.can_clone && (
              <button onClick={() => { setOpen(false); setDialog('clone') }} className="flex w-full items-center gap-2 px-3 py-1.5 hover:bg-raised">
                <Download className="size-4" aria-hidden /> git clone…
              </button>
            )}
          </div>
        </>
      )}
      {dialog && list && (
        <ProjectDialog kind={dialog} root={list.root} maxDepth={list.max_depth ?? 5} onClose={() => setDialog(null)} onDone={(name) => { setDialog(null); onCreated(name) }} />
      )}
    </div>
  )
}

export function ProjectDialog({ kind, root, maxDepth, onClose, onDone }: {
  kind: 'create' | 'clone'
  root: string
  maxDepth: number
  onClose: () => void
  onDone: (name: string) => void
}) {
  const [name, setName] = useState('')
  const [catalog, setCatalog] = useState<TemplateOrg[]>([])
  const [orgId, setOrgId] = useState('')
  const [templateId, setTemplateId] = useState('')
  const [themeId, setThemeId] = useState('')
  const org = catalog.find((item) => item.id === orgId) ?? catalog[0]
  const template = org?.templates.find((item) => item.id === templateId)
  const [url, setUrl] = useState('')
  const [gitInit, setGitInit] = useState(true)
  const [readme, setReadme] = useState(false)
  const [gitignore, setGitignore] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (kind !== 'create') return
    api.templates().then(setCatalog).catch(() => setError('テンプレート一覧を読み込めません。空のプロジェクトは作成できます。'))
  }, [kind])

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const result = kind === 'create'
        ? await api.createProject({ name, git_init: gitInit, readme, gitignore, choice: template ? {
          org: org.id, template: template.id, version: template.version, theme: themeId || template.theme,
        } : undefined })
        : await api.cloneProject({ url, name: name.trim() || undefined })
      onDone(result.name)
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.detail : '失敗しました')
    } finally {
      setBusy(false)
    }
  }

  const field = 'ir-field mt-1 w-full rounded-lg border border-border bg-bg px-3 py-2 outline-none focus:border-accent'
  return createPortal(
    <div role="dialog" aria-modal="true" aria-label={kind === 'create' ? '新しいプロジェクト' : 'git clone'}
      className="fixed inset-0 z-[90] flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <form onSubmit={submit} onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => { if (event.key === 'Enter' && (event.nativeEvent.isComposing || event.keyCode === 229)) event.preventDefault() }} className="max-h-[90dvh] w-full max-w-sm overflow-y-auto rounded-2xl border border-border bg-bg p-5">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">{kind === 'create' ? '新しいプロジェクト' : 'git clone'}</h2>
          <button type="button" onClick={onClose} className="rounded p-1 text-muted" aria-label="閉じる"><X className="size-4" aria-hidden /></button>
        </div>
        {kind === 'clone' && (
          <label className="mt-4 block text-sm">
            URL
            <input autoFocus value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://github.com/… か git@github.com:…" className={field} />
          </label>
        )}
        <label className="mt-4 block text-sm">
          名前{kind === 'clone' && <span className="text-muted">（空ならリポジトリ名）</span>}
          <input autoFocus={kind === 'create'} value={name} onChange={(event) => setName(event.target.value)} className={field}
            placeholder={kind === 'create' ? '例: 仕事/顧客A/app' : '例: 仕事/顧客A/site'} />
        </label>
        <p className="mt-1 text-xs text-muted">{maxDepth}階層まで</p>
        {kind === 'create' && (
          <div className="mt-3 space-y-1.5 text-sm">
            {org && <div className="mb-4 space-y-2">
              <label className="block">組織<select className={field} value={org.id}
                onChange={(e) => { setOrgId(e.target.value); setTemplateId(''); setThemeId('') }}>
                {catalog.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </select></label>
              <label className="block">テンプレート<select className={field} value={templateId}
                onChange={(e) => { setTemplateId(e.target.value); setThemeId('') }}>
                <option value="">空のプロジェクト</option>
                {org.templates.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
              </select></label>
              {template && <p className="text-xs text-muted">{template.description} · {template.version}</p>}
              {template?.base === 'web' && <label className="block">テーマ<select className={field}
                value={themeId || template.theme} onChange={(e) => setThemeId(e.target.value)}>
                {org.themes.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
              </select></label>}
            </div>}
            <label className="flex items-center gap-2"><input type="checkbox" checked={gitInit} onChange={(event) => setGitInit(event.target.checked)} /> git init する</label>
            {template ? <p className="text-xs text-muted">README と開発ルールを含みます。コマンドは実行しません。</p> : <>
            <label className="flex items-center gap-2"><input type="checkbox" checked={readme} onChange={(event) => setReadme(event.target.checked)} /> README.md を作る</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={gitignore} onChange={(event) => setGitignore(event.target.checked)} /> .gitignore を作る</label></>}
          </div>
        )}
        <p className="mt-3 truncate text-xs text-muted">{root}/{kind === 'create' ? name || '…' : name || '（リポジトリ名）'}</p>
        {error && <p className="mt-2 text-sm text-danger">{error}</p>}
        <div className="mt-4 flex justify-end gap-2">
          <button type="button" onClick={onClose} className="rounded-lg px-3 py-2 text-sm text-muted">やめる</button>
          <button type="submit" disabled={busy || (kind === 'create' ? !name.trim() : !url.trim())} className="ir-action">
            {busy ? (kind === 'clone' ? 'clone 中…' : '作成中…') : kind === 'create' ? '作成' : 'clone'}
          </button>
        </div>
      </form>
    </div>,
    document.body,
  )
}
