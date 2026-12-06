/** Handwritten digital ink notebook saved as clean, Git-diffable vector SVG (`.ink.svg`).
 * Supports stylus pressure (Apple Pencil / Android pen), palm rejection, pen/highlighter/eraser,
 * grid/ruled/blank paper, multi-page notes, and 1-click PNG snapshot export for AI conversion. */
import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Eraser, Hand, Highlighter, Pen, Plus, Redo2, Sparkles, Trash2, Undo2 } from 'lucide-react'
import { RangeSlider } from './StepSlider'

type InkPoint = [number, number, number] // [x, y, pressure 0..1]
type InkStroke = { id: string; tool: 'pen' | 'highlighter'; color: string; width: number; points: InkPoint[] }
type Paper = 'grid' | 'ruled' | 'blank'
type InkDoc = { version: 1; width: number; height: number; paper: Paper; pages: InkStroke[][] }

const PAGE_W = 1200
const PAGE_H = 1600
const EMPTY_DOC: InkDoc = { version: 1, width: PAGE_W, height: PAGE_H, paper: 'grid', pages: [[]] }
const COLORS = ['#111827', '#2563eb', '#dc2626', '#16a34a', '#d97706'] as const

export function isInkNote(path: string): boolean {
  return /\.ink\.svg$/i.test(path)
}

export function emptyInkSvg(): string {
  return serializeInk(EMPTY_DOC, 0)
}

export function parseInkSvg(svgText: string): InkDoc {
  const match = svgText.match(/<metadata[^>]*id="omni-ink"[^>]*>([\s\S]*?)<\/metadata>/)
  if (match) {
    try {
      const parsed = JSON.parse(match[1].replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&')) as InkDoc
      if (parsed && Array.isArray(parsed.pages) && parsed.pages.length > 0) {
        return {
          version: 1,
          width: parsed.width || PAGE_W,
          height: parsed.height || PAGE_H,
          paper: parsed.paper || 'grid',
          pages: parsed.pages,
        }
      }
    } catch { /* fall through */ }
  }
  return EMPTY_DOC
}

function strokePath(stroke: InkStroke): string {
  if (stroke.points.length === 0) return ''
  if (stroke.points.length === 1) {
    const [x, y] = stroke.points[0]
    return `M ${x.toFixed(1)} ${y.toFixed(1)} l 0.1 0.1`
  }
  const parts = [`M ${stroke.points[0][0].toFixed(1)} ${stroke.points[0][1].toFixed(1)}`]
  for (let i = 1; i < stroke.points.length; i++) {
    const [x0, y0] = stroke.points[i - 1]
    const [x1, y1] = stroke.points[i]
    const mx = ((x0 + x1) / 2).toFixed(1)
    const my = ((y0 + y1) / 2).toFixed(1)
    parts.push(`Q ${x0.toFixed(1)} ${y0.toFixed(1)} ${mx} ${my}`)
  }
  const last = stroke.points[stroke.points.length - 1]
  parts.push(`L ${last[0].toFixed(1)} ${last[1].toFixed(1)}`)
  return parts.join(' ')
}

function paperSvg(paper: Paper, w: number, h: number): string {
  if (paper === 'blank') return `<rect width="${w}" height="${h}" fill="#ffffff"/>`
  if (paper === 'ruled') {
    return `<defs><pattern id="paper-ruled" width="40" height="44" patternUnits="userSpaceOnUse"><line x1="0" y1="44" x2="40" y2="44" stroke="#e2e8f0" stroke-width="1"/></pattern></defs><rect width="${w}" height="${h}" fill="#ffffff"/><rect width="${w}" height="${h}" fill="url(#paper-ruled)"/>`
  }
  return `<defs><pattern id="paper-grid" width="36" height="36" patternUnits="userSpaceOnUse"><path d="M 36 0 L 0 0 0 36" fill="none" stroke="#e2e8f0" stroke-width="1"/></pattern></defs><rect width="${w}" height="${h}" fill="#ffffff"/><rect width="${w}" height="${h}" fill="url(#paper-grid)"/>`
}

export function serializeInk(doc: InkDoc, activePage = 0): string {
  const strokes = doc.pages[Math.min(activePage, doc.pages.length - 1)] ?? []
  const meta = JSON.stringify(doc).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  const paths = strokes.map((s) => {
    const avgPressure = s.points.reduce((acc, p) => acc + (p[2] || 0.5), 0) / Math.max(1, s.points.length)
    const sw = (s.width * (s.tool === 'highlighter' ? 1 : 0.7 + avgPressure * 0.7)).toFixed(2)
    return `  <path d="${strokePath(s)}" fill="none" stroke="${s.color}" stroke-width="${sw}" stroke-opacity="${s.tool === 'highlighter' ? '0.32' : '0.95'}" stroke-linecap="round" stroke-linejoin="round"/>`
  }).join('\n')
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${doc.width} ${doc.height}" width="${doc.width}" height="${doc.height}">\n`
    + `  <metadata id="omni-ink">${meta}</metadata>\n`
    + `  ${paperSvg(doc.paper, doc.width, doc.height)}\n`
    + (paths ? `${paths}\n` : '')
    + `</svg>\n`
}

export async function renderInkToPng(svgText: string): Promise<Blob | null> {
  const blob = new Blob([svgText], { type: 'image/svg+xml;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image()
      el.onload = () => resolve(el)
      el.onerror = reject
      el.src = url
    })
    const canvas = document.createElement('canvas')
    canvas.width = PAGE_W
    canvas.height = PAGE_H
    const ctx = canvas.getContext('2d')
    if (!ctx) return null
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
    return await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'))
  } catch {
    return null
  } finally {
    URL.revokeObjectURL(url)
  }
}

export default function InkNote({ docKey, text, readOnly, onChange, onAskAi }: {
  docKey: string
  text: string
  readOnly: boolean
  onChange: (svg: string) => void
  onAskAi?: (svg: string, pageIndex: number) => void
}) {
  const [doc, setDoc] = useState<InkDoc>(() => parseInkSvg(text))
  const [pageIdx, setPageIdx] = useState(0)
  const [tool, setTool] = useState<'pen' | 'highlighter' | 'eraser'>('pen')
  const [color, setColor] = useState<string>(COLORS[0])
  const [width, setWidth] = useState(3.5)
  const [penOnly, setPenOnly] = useState(false)
  const [zoom, setZoom] = useState(1)
  const [undoStack, setUndoStack] = useState<InkDoc[]>([])
  const [redoStack, setRedoStack] = useState<InkDoc[]>([])
  const [draft, setDraft] = useState<InkPoint[] | null>(null)
  const drawing = useRef(false)
  const lastKey = useRef(docKey)

  useEffect(() => {
    if (lastKey.current !== docKey) {
      lastKey.current = docKey
      setDoc(parseInkSvg(text))
      setPageIdx(0)
      setUndoStack([])
      setRedoStack([])
    }
  }, [docKey, text])

  const currentStrokes = useMemo(() => doc.pages[pageIdx] ?? [], [doc.pages, pageIdx])

  function commit(next: InkDoc, targetPage = pageIdx) {
    setUndoStack((s) => [...s.slice(-39), doc])
    setRedoStack([])
    setDoc(next)
    onChange(serializeInk(next, targetPage))
  }

  function undo() {
    if (!undoStack.length) return
    const prev = undoStack[undoStack.length - 1]
    setUndoStack((s) => s.slice(0, -1))
    setRedoStack((s) => [...s, doc])
    setDoc(prev)
    onChange(serializeInk(prev, Math.min(pageIdx, prev.pages.length - 1)))
  }

  function redo() {
    if (!redoStack.length) return
    const next = redoStack[redoStack.length - 1]
    setRedoStack((s) => s.slice(0, -1))
    setUndoStack((s) => [...s, doc])
    setDoc(next)
    onChange(serializeInk(next, Math.min(pageIdx, next.pages.length - 1)))
  }

  function pointOf(event: React.PointerEvent<SVGSVGElement>): InkPoint {
    const rect = event.currentTarget.getBoundingClientRect()
    const x = ((event.clientX - rect.left) / rect.width) * doc.width
    const y = ((event.clientY - rect.top) / rect.height) * doc.height
    const pressure = event.pointerType === 'pen' && event.pressure > 0 ? event.pressure : 0.5
    return [x, y, pressure]
  }

  function eraseStroke(id: string) {
    if (readOnly) return
    const nextPages = doc.pages.map((p, idx) => idx === pageIdx ? p.filter((s) => s.id !== id) : p)
    commit({ ...doc, pages: nextPages })
  }

  const btn = 'ui-pop rounded-lg border border-border px-2 py-1 text-xs text-muted hover:bg-surface hover:text-fg disabled:opacity-40'

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center gap-1.5 border-b border-border bg-bg px-2.5 py-1.5 text-xs">
        <button onClick={() => setTool('pen')} aria-pressed={tool === 'pen'} className={`${btn} flex items-center gap-1 ${tool === 'pen' ? 'bg-raised text-fg' : ''}`}>
          <Pen className="size-3.5" />ペン
        </button>
        <button onClick={() => setTool('highlighter')} aria-pressed={tool === 'highlighter'} className={`${btn} flex items-center gap-1 ${tool === 'highlighter' ? 'bg-raised text-fg' : ''}`}>
          <Highlighter className="size-3.5" />蛍光
        </button>
        <button onClick={() => setTool('eraser')} aria-pressed={tool === 'eraser'} className={`${btn} flex items-center gap-1 ${tool === 'eraser' ? 'bg-raised text-fg' : ''}`}>
          <Eraser className="size-3.5" />消しゴム
        </button>

        <div className="flex items-center gap-1.5 px-1">
          {COLORS.map((c) => (
            <button key={c} onClick={() => setColor(c)} aria-label={`ペンの色 ${c}`}
              className={`ui-pop-lg size-5 rounded-full border ${color === c ? 'ring-2 ring-accent' : 'border-border'}`} style={{ backgroundColor: c }} />
          ))}
        </div>

        <RangeSlider
          ariaLabel="線の太さ"
          title="ペンの太さ（クリックで標準に戻す）"
          min={1.5}
          max={14}
          step={0.5}
          value={width}
          defaultValue={3.5}
          dotColor={color}
          format={(v) => `${v.toFixed(1)}px`}
          onChange={setWidth}
          widthClass="w-16 sm:w-20"
        />

        <select aria-label="用紙" value={doc.paper} onChange={(e) => commit({ ...doc, paper: e.target.value as Paper })} className="rounded-lg border border-border bg-bg px-1.5 py-1 text-xs">
          <option value="grid">方眼</option>
          <option value="ruled">罫線</option>
          <option value="blank">無地</option>
        </select>

        <button onClick={() => setPenOnly((v) => !v)} aria-pressed={penOnly} title="タッチ入力を無視してペン入力だけ受け付けます（パームリジェクション）"
          className={`${btn} flex items-center gap-1 ${penOnly ? 'border-accent bg-accent/10 text-accent' : ''}`}>
          <Hand className="size-3.5" />ペン専用
        </button>

        <button onClick={undo} disabled={!undoStack.length || readOnly} className={btn} aria-label="元に戻す"><Undo2 className="size-3.5" /></button>
        <button onClick={redo} disabled={!redoStack.length || readOnly} className={btn} aria-label="やり直す"><Redo2 className="size-3.5" /></button>
        <button onClick={() => { if (window.confirm('このページの手書きをすべて消しますか？')) commit({ ...doc, pages: doc.pages.map((p, idx) => idx === pageIdx ? [] : p) }) }}
          disabled={!currentStrokes.length || readOnly} className={btn} aria-label="ページを消去" title="ページを消去"><Trash2 className="size-3.5" /></button>

        <span className="mx-1 h-4 w-px bg-border" />
        <button onClick={() => setPageIdx((i) => Math.max(0, i - 1))} disabled={pageIdx <= 0} className={btn} aria-label="前のページ"><ChevronLeft className="size-3.5" /></button>
        <span className="tabular-nums text-muted">{pageIdx + 1} / {doc.pages.length}</span>
        <button onClick={() => setPageIdx((i) => Math.min(doc.pages.length - 1, i + 1))} disabled={pageIdx >= doc.pages.length - 1} className={btn} aria-label="次のページ"><ChevronRight className="size-3.5" /></button>
        <button onClick={() => { const next = { ...doc, pages: [...doc.pages, []] }; const nextIdx = next.pages.length - 1; setPageIdx(nextIdx); commit(next, nextIdx) }}
          disabled={readOnly} className={btn} aria-label="ページを追加" title="ページを追加"><Plus className="size-3.5" /></button>

        <RangeSlider
          ariaLabel="キャンバスの拡大率"
          title="表示の拡大率（クリックで100%に戻す）"
          min={0.5}
          max={2}
          step={0.1}
          value={zoom}
          defaultValue={1}
          format={(v) => `${Math.round(v * 100)}%`}
          onChange={setZoom}
          widthClass="w-16 sm:w-20"
        />

        {onAskAi && (
          <button onClick={() => onAskAi(serializeInk(doc, pageIdx), pageIdx)}
            className="ui-pop ml-auto flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 text-xs text-accent-fg">
            <Sparkles className="size-3.5" />手書きをAIへ
          </button>
        )}
      </div>

      <div data-swipe-ignore="true" className="min-h-0 flex-1 overflow-auto bg-surface p-3">
        <div className="mx-auto shadow-md" style={{ width: `${Math.round(Math.min(900, PAGE_W) * zoom)}px`, maxWidth: zoom <= 1 ? '100%' : undefined }}>
          <svg
            aria-label="手書きキャンバス"
            viewBox={`0 0 ${doc.width} ${doc.height}`}
            className={`block w-full select-none rounded-lg border border-border bg-white ${readOnly ? '' : 'touch-none cursor-crosshair'}`}
            onPointerDown={(event) => {
              if (readOnly) return
              if (penOnly && event.pointerType === 'touch') return
              if (tool === 'eraser') return
              event.currentTarget.setPointerCapture(event.pointerId)
              drawing.current = true
              setDraft([pointOf(event)])
            }}
            onPointerMove={(event) => {
              if (!drawing.current) return
              const pt = pointOf(event)
              setDraft((prev) => prev ? [...prev, pt] : prev)
            }}
            onPointerUp={() => {
              if (!drawing.current) return
              drawing.current = false
              if (draft && draft.length > 0 && tool !== 'eraser') {
                const stroke: InkStroke = {
                  id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
                  tool,
                  color,
                  width: tool === 'highlighter' ? width * 6 : width,
                  points: draft,
                }
                const nextPages = doc.pages.map((p, idx) => idx === pageIdx ? [...p, stroke] : p)
                commit({ ...doc, pages: nextPages })
              }
              setDraft(null)
            }}
          >
            {doc.paper === 'grid' && (
              <>
                <defs>
                  <pattern id="ink-grid" width="36" height="36" patternUnits="userSpaceOnUse">
                    <path d="M 36 0 L 0 0 0 36" fill="none" stroke="#e2e8f0" strokeWidth="1" />
                  </pattern>
                </defs>
                <rect width={doc.width} height={doc.height} fill="url(#ink-grid)" />
              </>
            )}
            {doc.paper === 'ruled' && (
              <>
                <defs>
                  <pattern id="ink-ruled" width="40" height="44" patternUnits="userSpaceOnUse">
                    <line x1="0" y1="44" x2="40" y2="44" stroke="#e2e8f0" strokeWidth="1" />
                  </pattern>
                </defs>
                <rect width={doc.width} height={doc.height} fill="url(#ink-ruled)" />
              </>
            )}
            {currentStrokes.map((s) => (
              <path
                key={s.id}
                d={strokePath(s)}
                fill="none"
                stroke={s.color}
                strokeWidth={s.width}
                strokeOpacity={s.tool === 'highlighter' ? 0.32 : 0.95}
                strokeLinecap="round"
                strokeLinejoin="round"
                className={tool === 'eraser' ? 'cursor-pointer hover:opacity-40' : ''}
                onClick={() => { if (tool === 'eraser') eraseStroke(s.id) }}
              />
            ))}
            {draft && draft.length > 0 && tool !== 'eraser' && (
              <path
                d={strokePath({ id: 'draft', tool, color, width: tool === 'highlighter' ? width * 6 : width, points: draft })}
                fill="none"
                stroke={color}
                strokeWidth={tool === 'highlighter' ? width * 6 : width}
                strokeOpacity={tool === 'highlighter' ? 0.32 : 0.95}
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}
          </svg>
        </div>
      </div>
    </div>
  )
}
