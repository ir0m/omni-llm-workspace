import { useEffect, useId, useState } from 'react'
let queue = Promise.resolve()

const DARK = '(prefers-color-scheme: dark)'
const MAX_HEIGHT = 440

function useDark(): boolean {
  const [dark, setDark] = useState(() => window.matchMedia(DARK).matches)
  useEffect(() => {
    const query = window.matchMedia(DARK)
    const update = () => setDark(query.matches)
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])
  return dark
}

/** Render in a frame with no script, network or parent-page access. */
export default function MermaidView({ text }: { text: string }) {
  const id = useId().replace(/[^a-z0-9]/gi, '')
  const [document, setDocument] = useState('')
  const [error, setError] = useState('')
  // Width over height of the drawing: the frame can't measure its content, so it gets the drawing's shape
  const [ratio, setRatio] = useState<number | null>(null)
  const dark = useDark()
  useEffect(() => {
    let active = true
    queue = queue.catch(() => {}).then(async () => {
      if (!active) return
      try {
        const { default: mermaid } = await import('mermaid')
        mermaid.initialize({ startOnLoad: false, theme: dark ? 'dark' : 'default', securityLevel: 'strict', suppressErrorRendering: true, maxTextSize: 50000 })
        const { svg } = await mermaid.render('mermaid' + id, text)
        if (active) {
          const box = svg.match(/viewBox="[-\d.e]+ [-\d.e]+ ([\d.e]+) ([\d.e]+)"/)
          setRatio(box && Number(box[1]) > 0 && Number(box[2]) > 0 ? Number(box[1]) / Number(box[2]) : null)
          setDocument(`<html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:"><style>html{color-scheme:${dark ? 'dark' : 'light'}}body{margin:0}svg{display:block;width:100%;max-width:100%!important;height:100vh}</style></head><body>${svg}</body></html>`)
          setError('')
        }
      } catch (reason) { if (active) setError(reason instanceof Error ? reason.message : '図を表示できません') }
    })
    return () => { active = false }
  }, [text, id, dark])
  if (error) return <pre className="text-danger">{error}</pre>
  return document ? <iframe sandbox="" title="Mermaidの図" srcDoc={document} style={{ aspectRatio: ratio ?? undefined, height: ratio ? undefined : MAX_HEIGHT, maxHeight: MAX_HEIGHT, colorScheme: dark ? 'dark' : 'light' }}
    className="my-3 w-full border-0" /> : <span>図を描画中…</span>
}
