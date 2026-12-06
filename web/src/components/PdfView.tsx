import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Eraser, Highlighter, List, Pen, RotateCw, Save, Search, Sparkles, Undo2 } from 'lucide-react'
// The legacy build carries the polyfills that phones and tablets a few versions behind still need
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy } from 'pdfjs-dist/legacy/build/pdf.mjs'
import workerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url'
import { api, ApiError } from '../api'
import { RangeSlider } from './StepSlider'
import { useHorizontalSwipe } from '../swipe'

GlobalWorkerOptions.workerSrc = workerUrl

export type PdfStroke = {
  id: string
  tool: 'pen' | 'highlighter'
  color: string
  width: number
  /** Normalized coordinates (0..1) relative to page width & height so annotations survive zoom changes. */
  points: [number, number][]
}
type PdfAnnotFile = { version: 1; pages: Record<string, PdfStroke[]> }
type OutlineEntry = { title: string; page: number; depth: number }

/** Each URL owns its PDF.js loading task, including cancellation and worker cleanup. */
export function usePdf(url: string | null): { pdf: PDFDocumentProxy | null; error: string | null; loading: boolean } {
  const [result, setResult] = useState<{ url: string; pdf: PDFDocumentProxy | null; error: string | null } | null>(null)
  useEffect(() => {
    if (!url) return
    let active = true
    const task = getDocument({ url, withCredentials: true, useWasm: false })
    task.promise.then((pdf) => { if (active) setResult({ url, pdf, error: null }) })
      .catch((reason) => { if (active) setResult({ url, pdf: null, error: reason instanceof Error ? reason.message : 'PDFを読み込めませんでした' }) })
    return () => { active = false; void task.destroy().catch(() => {}) }
  }, [url])
  const current = result?.url === url ? result : null
  return { pdf: current?.pdf ?? null, error: current?.error ?? null, loading: !!url && !current }
}

/** One page drawn to fit its box: the full width (`fit="width"`), or the whole page inside the box (`fit="page"`). */
export function PdfPage({ pdf, number, fit = 'width', lazy = false, zoom = 1, rotation = 0, className = '',
  strokes = [], annotating = false, tool = 'pen', color = '#ef4444', width = 0.004, onAddStroke, onEraseStroke, onVisible }: {
  pdf: PDFDocumentProxy; number: number; fit?: 'width' | 'page'; lazy?: boolean; zoom?: number; rotation?: number; className?: string
  strokes?: PdfStroke[]; annotating?: boolean; tool?: 'pen' | 'highlighter' | 'eraser'; color?: string; width?: number
  onAddStroke?: (page: number, stroke: PdfStroke) => void
  onEraseStroke?: (page: number, id: string) => void
  onVisible?: (page: number) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [size, setSize] = useState({ width: 0, height: 0 })
  const [visible, setVisible] = useState(!lazy)
  const [ratio, setRatio] = useState(1.414)
  const [draft, setDraft] = useState<[number, number][] | null>(null)
  const drawing = useRef(false)

  useEffect(() => {
    const element = box.current!
    const resize = new ResizeObserver(() => setSize({ width: element.clientWidth, height: element.clientHeight }))
    resize.observe(element)
    if (!lazy) return () => resize.disconnect()
    const seen = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          setVisible(true)
          if (entry.intersectionRatio > 0.35) onVisible?.(number)
        }
      }
    }, { rootMargin: '600px', threshold: [0, 0.4] })
    seen.observe(element)
    return () => { resize.disconnect(); seen.disconnect() }
  }, [lazy, number, onVisible])

  const height = fit === 'page' ? size.height : 0
  const previous = useRef<Promise<unknown>>(Promise.resolve())
  const [failed, setFailed] = useState<string | null>(null)
  const [renderBox, setRenderBox] = useState({ w: 0, h: 0 })

  useEffect(() => {
    if (!visible || !size.width || number < 1 || number > pdf.numPages) return
    let cancelled = false
    let task: { cancel: () => void; promise: Promise<unknown> } | null = null
    const before = previous.current
    const done = (async () => {
      await before.catch(() => {})
      if (cancelled) return
      const page = await pdf.getPage(number)
      const target = canvas.current
      if (cancelled || !target) return
      const base = page.getViewport({ scale: 1, rotation })
      setRatio(base.height / base.width)
      const scale = (height ? Math.min(size.width / base.width, height / base.height) : (size.width / base.width) * zoom)
      const density = Math.min(window.devicePixelRatio || 1, 2)
      const viewport = page.getViewport({ scale: scale * density, rotation })
      target.width = Math.floor(viewport.width)
      target.height = Math.floor(viewport.height)
      const cssW = Math.floor(viewport.width / density)
      const cssH = Math.floor(viewport.height / density)
      target.style.width = `${cssW}px`
      target.style.height = `${cssH}px`
      setRenderBox({ w: cssW, h: cssH })
      task = page.render({ canvas: target, viewport })
      await task.promise
      setFailed(null)
    })()
    previous.current = done
    done.catch((reason) => {
      if (!cancelled) setFailed(reason instanceof Error ? reason.message : 'ページを描画できませんでした')
    })
    return () => { cancelled = true; task?.cancel() }
  }, [pdf, number, visible, size.width, height, zoom, rotation])

  function pointOf(event: React.PointerEvent<SVGSVGElement>): [number, number] {
    const rect = event.currentTarget.getBoundingClientRect()
    return [Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)),
            Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height))]
  }

  return <div ref={box} data-pdf-page={number}
    className={`${fit === 'page' ? 'flex h-full w-full items-center justify-center' : 'flex w-full justify-center'} ${className}`}
    style={fit === 'width' && size.width ? { minHeight: size.width * zoom * ratio } : undefined}>
    {failed && <p role="alert" className="p-3 text-sm text-danger">{number}ページを表示できません: {failed}</p>}
    <div className={`relative ${failed ? 'hidden' : ''}`} style={renderBox.w ? { width: renderBox.w, height: renderBox.h } : undefined}>
      <canvas ref={canvas} role="img" aria-label={`${number}ページ`} className="block bg-white shadow" />
      {(strokes.length > 0 || annotating) && renderBox.w > 0 && (
        <svg
          viewBox="0 0 1 1"
          preserveAspectRatio="none"
          className={`absolute inset-0 h-full w-full ${annotating ? 'touch-none cursor-crosshair' : 'pointer-events-none'}`}
          onPointerDown={(event) => {
            if (!annotating) return
            if (tool === 'eraser') return
            event.currentTarget.setPointerCapture(event.pointerId)
            drawing.current = true
            setDraft([pointOf(event)])
          }}
          onPointerMove={(event) => {
            if (!annotating || !drawing.current) return
            const pt = pointOf(event)
            setDraft((prev) => prev ? [...prev, pt] : prev)
          }}
          onPointerUp={() => {
            if (!drawing.current) return
            drawing.current = false
            if (draft && draft.length > 1 && tool !== 'eraser') {
              onAddStroke?.(number, { id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, tool, color, width, points: draft })
            }
            setDraft(null)
          }}
        >
          {strokes.map((stroke) => (
            <polyline
              key={stroke.id}
              fill="none"
              stroke={stroke.color}
              strokeWidth={stroke.width}
              strokeOpacity={stroke.tool === 'highlighter' ? 0.35 : 0.9}
              strokeLinecap="round"
              strokeLinejoin="round"
              points={stroke.points.map(([x, y]) => `${x},${y}`).join(' ')}
              className={annotating && tool === 'eraser' ? 'pointer-events-auto cursor-pointer' : ''}
              onClick={() => { if (annotating && tool === 'eraser') onEraseStroke?.(number, stroke.id) }}
            />
          ))}
          {draft && draft.length > 1 && tool !== 'eraser' && (
            <polyline fill="none" stroke={color} strokeWidth={width}
              strokeOpacity={tool === 'highlighter' ? 0.35 : 0.9} strokeLinecap="round" strokeLinejoin="round"
              points={draft.map(([x, y]) => `${x},${y}`).join(' ')} />
          )}
        </svg>
      )}
    </div>
  </div>
}

/** Interactive PDF viewer with page jump, zoom, rotate, outline, text search, non-destructive annotations, and AI page handoff. */
export default function PdfView({ url, project, path, canEdit = false, onAskAi }: {
  url: string | null
  project?: string
  path?: string
  canEdit?: boolean
  onAskAi?: (page: number) => void
}) {
  const { pdf, error, loading } = usePdf(url)
  const container = useRef<HTMLDivElement>(null)
  const [page, setPage] = useState(1)
  const [zoom, setZoom] = useState(1)
  const [rotation, setRotation] = useState(0)
  const [outlineOpen, setOutlineOpen] = useState(false)
  const [outline, setOutline] = useState<OutlineEntry[]>([])
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<number[]>([])
  const [searching, setSearching] = useState(false)
  const [annotating, setAnnotating] = useState(false)
  const [tool, setTool] = useState<'pen' | 'highlighter' | 'eraser'>('highlighter')
  const [color, setColor] = useState('#f59e0b')
  const [annotSize, setAnnotSize] = useState(5)
  const [annots, setAnnots] = useState<Record<string, PdfStroke[]>>({})
  const [annotHash, setAnnotHash] = useState<string | null>(null)
  const [annotDirty, setAnnotDirty] = useState(false)
  const [annotMsg, setAnnotMsg] = useState<string | null>(null)

  const annotPath = project && path && path.toLowerCase().endsWith('.pdf') ? `${path}.annot.json` : null

  useEffect(() => {
    setPage(1); setHits([]); setOutline([])
    if (!pdf) return
    let active = true
    void (async () => {
      try {
        const raw = await pdf.getOutline()
        if (!raw || !active) return
        const flat: OutlineEntry[] = []
        const walk = async (items: typeof raw, depth: number) => {
          for (const item of items) {
            let dest = item.dest
            if (typeof dest === 'string') dest = await pdf.getDestination(dest)
            let p = 1
            if (Array.isArray(dest) && dest[0]) {
              try { p = (await pdf.getPageIndex(dest[0])) + 1 } catch { /* ignore */ }
            }
            flat.push({ title: item.title, page: p, depth })
            if (item.items?.length) await walk(item.items, depth + 1)
          }
        }
        await walk(raw, 0)
        if (active) setOutline(flat)
      } catch { /* no outline */ }
    })()
    return () => { active = false }
  }, [pdf])

  useEffect(() => {
    setAnnots({}); setAnnotHash(null); setAnnotDirty(false); setAnnotMsg(null)
    if (!project || !annotPath) return
    let active = true
    api.fileFull(project, annotPath).then((file) => {
      if (!active || file.kind !== 'text') return
      try {
        const parsed = JSON.parse(file.text) as PdfAnnotFile
        if (parsed && typeof parsed.pages === 'object') {
          setAnnots(parsed.pages)
          setAnnotHash(file.hash ?? null)
        }
      } catch { /* ignore malformed sidecar */ }
    }).catch(() => { /* no sidecar yet */ })
    return () => { active = false }
  }, [project, annotPath])

  const jumpTo = useCallback((next: number) => {
    if (!pdf) return
    const clamped = Math.max(1, Math.min(pdf.numPages, next))
    setPage(clamped)
    const target = container.current?.querySelector(`[data-pdf-page="${clamped}"]`)
    target?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [pdf])

  const pageSwipe = useHorizontalSwipe({
    enabled: !annotating && !!pdf && pdf.numPages > 1,
    onPrev: () => jumpTo(page - 1),
    onNext: () => jumpTo(page + 1),
  })

  async function runSearch(event: React.FormEvent) {
    event.preventDefault()
    if (!pdf || !query.trim()) { setHits([]); return }
    setSearching(true)
    const needle = query.trim().toLowerCase()
    const matched: number[] = []
    try {
      for (let i = 1; i <= pdf.numPages; i++) {
        const p = await pdf.getPage(i)
        const content = await p.getTextContent()
        const text = content.items.map((item) => ('str' in item ? item.str : '')).join(' ').toLowerCase()
        if (text.includes(needle)) matched.push(i)
      }
      setHits(matched)
      if (matched.length > 0) jumpTo(matched[0])
    } finally {
      setSearching(false)
    }
  }

  async function saveAnnots() {
    if (!project || !annotPath || !canEdit) return
    const payload: PdfAnnotFile = { version: 1, pages: annots }
    const text = JSON.stringify(payload, null, 2) + '\n'
    try {
      const saved = await api.saveFile(project, annotPath, text, annotHash, annotHash === null)
      setAnnotHash(saved.hash)
      setAnnotDirty(false)
      setAnnotMsg('注釈を保存しました')
      window.setTimeout(() => setAnnotMsg(null), 2000)
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        const latest = await api.fileFull(project, annotPath)
        if (latest.kind === 'text' && latest.hash) {
          const saved = await api.saveFile(project, annotPath, text, latest.hash, false)
          setAnnotHash(saved.hash); setAnnotDirty(false); setAnnotMsg('注釈を保存しました')
          return
        }
      }
      setAnnotMsg(caught instanceof Error ? caught.message : '注釈を保存できませんでした')
    }
  }

  function addStroke(pageNum: number, stroke: PdfStroke) {
    const key = String(pageNum)
    setAnnots((prev) => ({ ...prev, [key]: [...(prev[key] ?? []), stroke] }))
    setAnnotDirty(true)
  }

  function eraseStroke(pageNum: number, id: string) {
    const key = String(pageNum)
    setAnnots((prev) => ({ ...prev, [key]: (prev[key] ?? []).filter((s) => s.id !== id) }))
    setAnnotDirty(true)
  }

  function undoStroke() {
    const key = String(page)
    setAnnots((prev) => {
      const list = prev[key] ?? []
      if (!list.length) return prev
      return { ...prev, [key]: list.slice(0, -1) }
    })
    setAnnotDirty(true)
  }

  if (error && !pdf) return <p role="alert" className="p-4 text-sm text-danger">PDFを表示できません: {error}</p>
  if (!pdf) return <p className="p-4 text-sm text-muted">{loading ? 'PDFを読み込み中…' : ''}</p>

  const btn = 'ui-pop rounded-lg border border-border px-2 py-1 text-xs text-muted hover:bg-surface hover:text-fg disabled:opacity-40'

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center gap-1.5 border-b border-border bg-bg px-2.5 py-1.5 text-xs">
        <button onClick={() => jumpTo(page - 1)} disabled={page <= 1} className={btn} aria-label="前のページ"><ChevronLeft className="size-3.5" /></button>
        <label className="flex items-center gap-1 text-muted">
          <input type="number" min={1} max={pdf.numPages} value={page} aria-label="ページ番号"
            onChange={(e) => jumpTo(Number(e.target.value) || 1)}
            className="w-12 rounded border border-border bg-bg px-1.5 py-0.5 text-center text-fg" />
          <span>/ {pdf.numPages}</span>
        </label>
        <button onClick={() => jumpTo(page + 1)} disabled={page >= pdf.numPages} className={btn} aria-label="次のページ"><ChevronRight className="size-3.5" /></button>
        {pdf.numPages > 1 && (
          <RangeSlider
            ariaLabel="ページ移動"
            title="ページをスライダーで移動"
            min={1}
            max={pdf.numPages}
            step={1}
            value={page}
            format={(v) => `${v}頁`}
            onChange={jumpTo}
            widthClass="w-16 sm:w-24"
          />
        )}

        <span className="mx-1 h-4 w-px bg-border" />
        <RangeSlider
          ariaLabel="PDF拡大率"
          title="拡大率（クリックで100%に戻す）"
          min={0.5}
          max={2.5}
          step={0.1}
          value={zoom}
          defaultValue={1}
          format={(v) => `${Math.round(v * 100)}%`}
          onChange={setZoom}
        />
        <button onClick={() => setRotation((r) => (r + 90) % 360)} className={btn} aria-label="回転" title="90°回転"><RotateCw className="size-3.5" /></button>

        {outline.length > 0 && (
          <button onClick={() => setOutlineOpen((v) => !v)} aria-pressed={outlineOpen} className={`${btn} ${outlineOpen ? 'bg-raised text-fg' : ''}`} title="目次">
            <List className="size-3.5" />
          </button>
        )}
        <button onClick={() => setSearchOpen((v) => !v)} aria-pressed={searchOpen} className={`${btn} ${searchOpen ? 'bg-raised text-fg' : ''}`} aria-label="PDF内を検索" title="PDF内を検索">
          <Search className="size-3.5" />
        </button>

        {annotPath && canEdit && (
          <button onClick={() => setAnnotating((v) => !v)} aria-pressed={annotating}
            className={`${btn} flex items-center gap-1 ${annotating ? 'border-accent bg-accent/10 text-accent' : ''}`}>
            <Highlighter className="size-3.5" />注釈
          </button>
        )}

        {onAskAi && (
          <button onClick={() => onAskAi(page)}
            className="ui-pop ml-auto flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 text-xs text-accent-fg" title="表示中の1ページだけ抽出してAIへ渡す（省トークン）">
            <Sparkles className="size-3.5" />{page}頁をAIへ
          </button>
        )}
      </div>

      {searchOpen && (
        <form onSubmit={runSearch} className="flex flex-wrap items-center gap-2 border-b border-border bg-surface px-3 py-1.5 text-xs">
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="PDF内の文字を検索…" aria-label="PDF検索語"
            className="min-w-0 flex-1 rounded border border-border bg-bg px-2 py-1" />
          <button type="submit" disabled={searching} className="rounded bg-accent px-2.5 py-1 text-accent-fg">{searching ? '検索中…' : '検索'}</button>
          {hits.length > 0 && <div className="flex flex-wrap items-center gap-1">
            <span className="text-muted">{hits.length}ページ一致:</span>
            {hits.slice(0, 12).map((p) => (
              <button key={p} type="button" onClick={() => jumpTo(p)} className={`rounded border px-1.5 py-0.5 ${p === page ? 'border-accent text-accent' : 'border-border'}`}>{p}</button>
            ))}
          </div>}
        </form>
      )}

      {annotating && annotPath && canEdit && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-border bg-surface px-3 py-1.5 text-xs">
          <button onClick={() => { setTool('highlighter'); setColor('#f59e0b') }} aria-pressed={tool === 'highlighter'}
            className={`${btn} flex items-center gap-1 ${tool === 'highlighter' ? 'bg-raised text-fg' : ''}`}><Highlighter className="size-3.5" />蛍光ペン</button>
          <button onClick={() => { setTool('pen'); setColor('#ef4444') }} aria-pressed={tool === 'pen'}
            className={`${btn} flex items-center gap-1 ${tool === 'pen' ? 'bg-raised text-fg' : ''}`}><Pen className="size-3.5" />ペン</button>
          <button onClick={() => setTool('eraser')} aria-pressed={tool === 'eraser'}
            className={`${btn} flex items-center gap-1 ${tool === 'eraser' ? 'bg-raised text-fg' : ''}`}><Eraser className="size-3.5" />消しゴム</button>
          {(['#f59e0b', '#ef4444', '#2563eb', '#16a34a'] as const).map((c) => (
            <button key={c} onClick={() => setColor(c)} aria-label={`色 ${c}`}
              className={`ui-pop-lg size-5 rounded-full border ${color === c ? 'ring-2 ring-accent' : 'border-border'}`} style={{ backgroundColor: c }} />
          ))}
          <RangeSlider
            ariaLabel="注釈の太さ"
            title="注釈ペンの太さ（クリックで標準に戻す）"
            min={2}
            max={12}
            step={1}
            value={annotSize}
            defaultValue={5}
            dotColor={color}
            format={(v) => `${v}px`}
            onChange={setAnnotSize}
            widthClass="w-16"
          />
          <button onClick={undoStroke} className={btn} aria-label="1つ戻す"><Undo2 className="size-3.5" /></button>
          <button onClick={() => void saveAnnots()} disabled={!annotDirty}
            className="ui-pop ml-auto flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 text-accent-fg disabled:opacity-40">
            <Save className="size-3.5" />注釈を保存
          </button>
          {annotMsg && <span className="text-muted">{annotMsg}</span>}
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        {outlineOpen && outline.length > 0 && (
          <aside className="w-56 shrink-0 overflow-y-auto border-r border-border bg-bg p-2 text-xs">
            <p className="mb-1.5 font-medium text-muted">目次</p>
            <ul className="space-y-0.5">
              {outline.map((item, idx) => (
                <li key={idx}>
                  <button onClick={() => jumpTo(item.page)} style={{ paddingLeft: `${item.depth * 10 + 6}px` }}
                    className="flex w-full items-center justify-between gap-2 rounded py-1 pr-2 text-left hover:bg-raised">
                    <span className="truncate">{item.title}</span>
                    <span className="shrink-0 text-muted">{item.page}</span>
                  </button>
                </li>
              ))}
            </ul>
          </aside>
        )}
        <div
          ref={container}
          data-swipe-ignore={annotating ? 'true' : undefined}
          {...pageSwipe}
          className="min-h-0 flex-1 overflow-auto bg-surface"
        >
          <div className="mx-auto flex w-full max-w-4xl flex-col gap-3 p-3">
            {Array.from({ length: pdf.numPages }, (_, index) => {
              const num = index + 1
              return (
                <PdfPage
                  key={num}
                  pdf={pdf}
                  number={num}
                  lazy
                  zoom={zoom}
                  rotation={rotation}
                  strokes={annots[String(num)] ?? []}
                  annotating={annotating}
                  tool={tool}
                  color={color}
                  width={tool === 'highlighter' ? annotSize * 0.0044 : annotSize * 0.00085}
                  onAddStroke={addStroke}
                  onEraseStroke={eraseStroke}
                  onVisible={setPage}
                />
              )
            })}
          </div>
        </div>
      </div>
    </div>
  )
}
