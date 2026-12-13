import { useEffect, useState } from 'react'
import { ExternalLink } from 'lucide-react'

/**
 * An image shown fitted to the pane. A checkerboard shows through transparent parts.
 * `vector` (SVG) fills the pane when fitted, since SVGs often have no fixed pixel size.
 */
export default function ImageView({ src, name, vector = false, openable = true }: {
  src: string; name: string; vector?: boolean; openable?: boolean
}) {
  const [size, setSize] = useState<{ width: number; height: number } | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => { setFailed(false); setSize(null) }, [src])

  const fitted = vector ? 'h-full w-full object-contain' : 'max-h-full max-w-full object-contain'
  return <div className="flex min-h-0 min-w-0 flex-1 flex-col">
    <div className="flex items-center gap-2 border-b border-border px-3 py-1 text-xs text-muted">
      <span className="min-w-0 flex-1 truncate" role="status">
        {failed ? '画像を表示できませんでした（形式や内容を確認してください）' : size ? `${size.width} × ${size.height} px` : '読み込み中…'}
      </span>
      {openable && <a href={src} target="_blank" rel="noopener noreferrer" className="flex items-center gap-1 rounded px-1.5 py-0.5 hover:text-fg">
        <ExternalLink className="size-3.5" aria-hidden />別のタブで開く
      </a>}
    </div>
    <div className="checkerboard flex min-h-0 flex-1 items-center justify-center overflow-auto p-3">
      {!failed && <img src={src} alt={name} draggable={false}
        onLoad={(event) => setSize({ width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight })}
        onError={() => setFailed(true)}
        className={fitted} />}
    </div>
  </div>
}
