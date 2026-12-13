import { useEffect, useRef } from 'react'
import { basicSetup } from 'codemirror'
import { autocompletion } from '@codemirror/autocomplete'
import { Compartment, EditorState, type Extension } from '@codemirror/state'
import { EditorView, keymap } from '@codemirror/view'
import { indentWithTab } from '@codemirror/commands'
import { StreamLanguage, syntaxHighlighting } from '@codemirror/language'
import { markdown } from '@codemirror/lang-markdown'
import { c, cpp, java, kotlin } from '@codemirror/legacy-modes/mode/clike'
import { css, sCSS } from '@codemirror/legacy-modes/mode/css'
import { diff } from '@codemirror/legacy-modes/mode/diff'
import { dockerFile } from '@codemirror/legacy-modes/mode/dockerfile'
import { go } from '@codemirror/legacy-modes/mode/go'
import { javascript, json, typescript } from '@codemirror/legacy-modes/mode/javascript'
import { python } from '@codemirror/legacy-modes/mode/python'
import { rust } from '@codemirror/legacy-modes/mode/rust'
import { shell } from '@codemirror/legacy-modes/mode/shell'
import { standardSQL } from '@codemirror/legacy-modes/mode/sql'
import { stex } from '@codemirror/legacy-modes/mode/stex'
import { toml } from '@codemirror/legacy-modes/mode/toml'
import { html, xml } from '@codemirror/legacy-modes/mode/xml'
import { yaml } from '@codemirror/legacy-modes/mode/yaml'
import { classHighlighter } from '@lezer/highlight'

// Colors come from the app's tokens (index.css), so the editor follows light and dark like the rest of the screen.
const theme = EditorView.theme({
  '&': { height: '100%', fontSize: '14px', backgroundColor: 'var(--color-bg)', color: 'var(--color-fg)' },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { fontFamily: 'var(--font-mono)', lineHeight: '1.6' },
  '.cm-content': { caretColor: 'var(--color-fg)', padding: '12px 0' },
  '.cm-cursor': { borderLeftColor: 'var(--color-fg)' },
  '.cm-gutters': { backgroundColor: 'var(--color-surface)', color: 'var(--color-muted)', border: 'none' },
  '.cm-activeLine': { backgroundColor: 'color-mix(in srgb, var(--color-raised) 55%, transparent)' },
  '.cm-activeLineGutter': { backgroundColor: 'var(--color-raised)' },
  '&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, ::selection':
    { backgroundColor: 'color-mix(in srgb, var(--color-accent) 28%, transparent)' },
  '.cm-panels': { backgroundColor: 'var(--color-surface)', color: 'var(--color-fg)' },
  '.cm-tooltip': { backgroundColor: 'var(--color-surface)', color: 'var(--color-fg)', border: '1px solid var(--color-border)' },
})

function language(path: string): Extension[] {
  const base = path.split('/').pop()?.toLowerCase() ?? ''
  if (base === 'dockerfile' || base.startsWith('dockerfile.')) return [StreamLanguage.define(dockerFile)]
  const extension = base.includes('.') ? base.slice(base.lastIndexOf('.') + 1) : ''
  if (['md', 'markdown', 'mdx'].includes(extension)) return [markdown()]
  if (['tex', 'sty', 'cls', 'bib'].includes(extension)) return [StreamLanguage.define(stex)]
  if (['py', 'pyi', 'pyw'].includes(extension)) return [StreamLanguage.define(python)]
  if (['ts', 'tsx', 'mts', 'cts'].includes(extension)) return [StreamLanguage.define(typescript)]
  if (['js', 'jsx', 'mjs', 'cjs'].includes(extension)) return [StreamLanguage.define(javascript)]
  if (['json', 'jsonc', 'jsonl'].includes(extension)) return [StreamLanguage.define(json)]
  if (['sh', 'bash', 'zsh', 'fish'].includes(extension)) return [StreamLanguage.define(shell)]
  if (['c', 'h'].includes(extension)) return [StreamLanguage.define(c)]
  if (['cc', 'cpp', 'cxx', 'hpp', 'hh'].includes(extension)) return [StreamLanguage.define(cpp)]
  if (extension === 'java') return [StreamLanguage.define(java)]
  if (['kt', 'kts'].includes(extension)) return [StreamLanguage.define(kotlin)]
  if (extension === 'rs') return [StreamLanguage.define(rust)]
  if (extension === 'go') return [StreamLanguage.define(go)]
  if (['yml', 'yaml'].includes(extension)) return [StreamLanguage.define(yaml)]
  if (extension === 'toml') return [StreamLanguage.define(toml)]
  if (extension === 'css') return [StreamLanguage.define(css)]
  if (['scss', 'sass'].includes(extension)) return [StreamLanguage.define(sCSS)]
  if (['html', 'htm'].includes(extension)) return [StreamLanguage.define(html)]
  if (['xml', 'svg'].includes(extension)) return [StreamLanguage.define(xml)]
  if (extension === 'sql') return [StreamLanguage.define(standardSQL)]
  if (['diff', 'patch'].includes(extension)) return [StreamLanguage.define(diff)]
  return []
}

const PROSE = /\.(md|markdown|mdx|tex|typ|txt)$/i

export type OutlineItem = { line: number; label: string; level: number }

/** Zero-token client-side outline extractor for headings and top-level symbols. */
export function extractOutline(path: string, text: string): OutlineItem[] {
  const ext = path.includes('.') ? path.slice(path.lastIndexOf('.') + 1).toLowerCase() : ''
  const lines = text.split('\n')
  const items: OutlineItem[] = []
  for (let i = 0; i < lines.length && items.length < 150; i++) {
    const line = lines[i]
    if (['md', 'markdown', 'mdx'].includes(ext)) {
      const m = line.match(/^(#{1,4})\s+(.+?)\s*#*$/)
      if (m) items.push({ line: i + 1, label: m[2].trim(), level: m[1].length })
    } else if (ext === 'typ') {
      const m = line.match(/^(=+)\s+(.+)/)
      if (m) items.push({ line: i + 1, label: m[2].trim(), level: Math.min(4, m[1].length) })
    } else if (['tex', 'sty', 'cls'].includes(ext)) {
      const m = line.match(/^\\(section|subsection|subsubsection|chapter)\*?\{([^}]+)\}/)
      if (m) items.push({ line: i + 1, label: m[2].trim(), level: m[1] === 'chapter' ? 1 : m[1] === 'section' ? 2 : 3 })
    } else if (['py', 'pyi'].includes(ext)) {
      const m = line.match(/^(\s*)(?:async\s+)?(def|class)\s+([A-Za-z_][A-Za-z0-9_]*)/)
      if (m && m[1].length <= 4) items.push({ line: i + 1, label: `${m[2]} ${m[3]}`, level: m[1].length > 0 ? 2 : 1 })
    } else if (['ts', 'tsx', 'js', 'jsx', 'mjs', 'cjs'].includes(ext)) {
      const m = line.match(/^(?:export\s+(?:default\s+)?)?(?:async\s+)?(function|class|interface|type|const)\s+([A-Za-z_$][A-Za-z0-9_$]*)/)
      if (m) items.push({ line: i + 1, label: `${m[1]} ${m[2]}`, level: 1 })
    } else if (ext === 'rs') {
      const m = line.match(/^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(fn|struct|enum|trait|impl)\s+([A-Za-z_][A-Za-z0-9_]*)/)
      if (m) items.push({ line: i + 1, label: `${m[1]} ${m[2]}`, level: 1 })
    } else if (ext === 'go') {
      const m = line.match(/^(func|type)\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)/)
      if (m) items.push({ line: i + 1, label: `${m[1]} ${m[2]}`, level: 1 })
    }
  }
  return items
}

export type EditorSelection = { fromLine: number; toLine: number; text: string }

/**
 * A CodeMirror editor for one loaded file. `docKey` identifies the loaded content: the editor is rebuilt when it
 * changes (another file, or the same file read again from the server) and keeps its own text in between.
 */
export default function Editor({ docKey, path, text, readOnly, jump, notePaths = [], onChange, onSave, onSelectionChange }: {
  docKey: string; path: string; text: string; readOnly: boolean
  /** Move the cursor (or highlight a range) to this line; a new `tick` repeats a jump to the same line */
  jump?: { line: number; endLine?: number; tick: number } | null
  notePaths?: string[]
  onChange: (text: string) => void; onSave: () => void
  onSelectionChange?: (selection: EditorSelection) => void
}) {
  const host = useRef<HTMLDivElement>(null)
  const permission = useRef(new Compartment())
  const editor = useRef<EditorView | null>(null)
  const paths = useRef(notePaths)
  paths.current = notePaths
  const callbacks = useRef({ onChange, onSave, onSelectionChange })
  callbacks.current = { onChange, onSave, onSelectionChange }

  useEffect(() => {
    const view = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: text,
        extensions: [
          keymap.of([{ key: 'Mod-s', preventDefault: true, run: () => { callbacks.current.onSave(); return true } }, indentWithTab]),
          basicSetup,
          syntaxHighlighting(classHighlighter),
          theme,
          ...language(path),
          ...(/\.(md|markdown)$/i.test(path) ? [autocompletion({ override: [(context) => {
            const match = context.matchBefore(/\[\[[^\]\n]*$/)
            if (!match) return null
            return { from: match.from + 2, options: paths.current.map((name) => ({ label: name.replace(/\.(md|markdown)$/i, ''), type: 'text',
              apply: (view, _completion, from, to) => {
                const suffix = view.state.doc.sliceString(to, to + 2) === ']]' ? '' : ']]'
                const insert = name.replace(/\.(md|markdown)$/i, '') + suffix
                view.dispatch({ changes: { from, to, insert }, selection: { anchor: from + insert.length } })
              } })), validFor: /^[^\]\n]*$/ }
          }] })] : []),
          ...(PROSE.test(path) ? [EditorView.lineWrapping] : []),
          permission.current.of(EditorState.readOnly.of(readOnly)),
          EditorView.contentAttributes.of({ 'aria-label': `${path} の編集` }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) callbacks.current.onChange(update.state.doc.toString())
            if ((update.selectionSet || update.docChanged) && callbacks.current.onSelectionChange) {
              const range = update.state.selection.main
              const fromLine = update.state.doc.lineAt(range.from).number
              const toLine = update.state.doc.lineAt(range.to).number
              const selectedText = range.empty ? '' : update.state.sliceDoc(range.from, range.to)
              callbacks.current.onSelectionChange({ fromLine, toLine, text: selectedText })
            }
          }),
        ],
      }),
    })
    editor.current = view
    return () => { view.destroy(); editor.current = null }
    // `text` is only the starting content for this docKey; later edits live in the editor itself.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docKey])

  useEffect(() => {
    editor.current?.dispatch({ effects: permission.current.reconfigure(EditorState.readOnly.of(readOnly)) })
  }, [readOnly])

  useEffect(() => {
    const view = editor.current
    if (!view || !jump) return
    const total = view.state.doc.lines
    const startLine = view.state.doc.line(Math.max(1, Math.min(jump.line, total)))
    const endLine = jump.endLine && jump.endLine >= jump.line
      ? view.state.doc.line(Math.max(1, Math.min(jump.endLine, total)))
      : null
    view.dispatch({
      selection: endLine ? { anchor: startLine.from, head: endLine.to } : { anchor: startLine.from },
      effects: EditorView.scrollIntoView(startLine.from, { y: 'center' }),
    })
    view.focus()
  }, [jump, docKey])

  return <div ref={host} className="h-full min-h-0 overflow-hidden" />
}
