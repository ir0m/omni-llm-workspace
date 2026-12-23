/** A patch with its added and removed lines colored. */
import type { FileDiff } from '../api'

export default function DiffView({ diff }: { diff: FileDiff }) {
  return <>
    {diff.truncated && <p className="p-3 text-xs text-muted">差分が大きいため先頭部分を表示しています</p>}
    <pre className="min-w-full w-max py-3 font-mono text-xs leading-5"><code>{diff.patch ? diff.patch.split('\n').map((line, index) =>
      <span key={index} className={`block px-3 ${line.startsWith('@@') ? 'bg-accent/10 text-accent'
        : line.startsWith('+++') || line.startsWith('---') ? 'text-muted'
        : line.startsWith('+') ? 'bg-ok/10 text-ok' : line.startsWith('-') ? 'bg-danger/10 text-danger' : ''}`}>
        {line || '\u00a0'}
      </span>) : <span className="px-3 text-muted">差分はありません</span>}</code></pre>
  </>
}
