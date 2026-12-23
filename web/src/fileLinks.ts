/** Resolve file links (file://, absolute, or project-relative paths with #L10-L20, :10, #heading, or #page=2) into files to open. */
import type { ProjectList } from './api'

export type DocsTarget = {
  project: string
  path?: string
  line?: number
  endLine?: number
  heading?: string
  page?: number
}

const SAFE_EXTERNAL = /^(https?:|mailto:|tel:)/i
const BLOCKED_SCHEME = /^(javascript:|vbscript:|data:)/i

/** Safe react-markdown urlTransform that keeps file:// and relative file links while blocking dangerous schemes. */
export function markdownUrlTransform(url: string): string {
  const trimmed = url.trim()
  if (!trimmed) return ''
  if (BLOCKED_SCHEME.test(trimmed)) return ''
  if (SAFE_EXTERNAL.test(trimmed) || /^file:/i.test(trimmed) || trimmed.startsWith('/') || trimmed.startsWith('#')) {
    return trimmed
  }
  // Reject unknown schemes (e.g. custom:foo) while keeping relative paths like src/app.ts:42
  const colon = trimmed.indexOf(':')
  const slash = trimmed.indexOf('/')
  if (colon > 0 && (slash === -1 || colon < slash)) {
    // Allow path:line (e.g. main.py:12) or Windows-free relative filenames with line numbers
    if (/^[^:/?#]+:\d+(?::\d+|-\d+)?(?:#.*)?$/.test(trimmed)) return trimmed
    return ''
  }
  return trimmed
}

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

function normalizePath(raw: string): string | null {
  const parts: string[] = []
  for (const part of raw.replace(/\\/g, '/').split('/')) {
    if (!part || part === '.') continue
    if (part === '..') return null
    parts.push(part)
  }
  return parts.join('/')
}

function parseLocation(rawHref: string): { rawPath: string; absolute: boolean; line?: number; endLine?: number; heading?: string; page?: number } | null {
  const trimmed = rawHref.trim()
  if (!trimmed || trimmed.startsWith('#') || SAFE_EXTERNAL.test(trimmed) || BLOCKED_SCHEME.test(trimmed)) return null

  let rest = trimmed
  let hadFileScheme = false
  if (/^file:/i.test(rest)) {
    hadFileScheme = true
    rest = rest.replace(/^file:\/\/(?:localhost)?/i, '')
    if (!rest.startsWith('/')) rest = '/' + rest.replace(/^\/+/, '')
  } else if (/^[a-z][a-z0-9+.-]*:\/\//i.test(rest)) {
    return null
  }

  let fragment = ''
  const hashIdx = rest.indexOf('#')
  if (hashIdx >= 0) {
    fragment = safeDecode(rest.slice(hashIdx + 1))
    rest = rest.slice(0, hashIdx)
  }
  const queryIdx = rest.indexOf('?')
  if (queryIdx >= 0) rest = rest.slice(0, queryIdx)

  let rawPath = safeDecode(rest)
  let line: number | undefined
  let endLine: number | undefined
  let heading: string | undefined
  let page: number | undefined

  // Parse trailing :line, :line:col, or :line-endLine on the path itself
  const colonMatch = rawPath.match(/^(.*):(\d+)(?:(?::\d+)|(?:-(\d+)))?$/)
  if (colonMatch && colonMatch[1]) {
    rawPath = colonMatch[1]
    line = Number(colonMatch[2])
    if (colonMatch[3]) endLine = Number(colonMatch[3])
  }

  if (fragment) {
    const lineMatch = fragment.match(/^L(\d+)(?:-L?(\d+))?$/i)
    const pageMatch = fragment.match(/^page=(\d+)$/i)
    if (lineMatch) {
      line = Number(lineMatch[1])
      if (lineMatch[2]) endLine = Number(lineMatch[2])
    } else if (pageMatch) {
      page = Number(pageMatch[1])
    } else {
      heading = fragment
    }
  }

  if (!rawPath) return null
  const absolute = hadFileScheme || rawPath.startsWith('/')
  return { rawPath, absolute, line, endLine, heading, page }
}

/**
 * Map a href or tool-call path to a `{ project, path, line, endLine, heading, page }` Docs target.
 * Returns null if the link is external, invalid, or outside known projects.
 */
export function resolveFileLink(
  href: string,
  projects: ProjectList | null | undefined,
  currentProject?: string | null,
): DocsTarget | null {
  const parsed = parseLocation(href)
  if (!parsed) return null

  const { rawPath, absolute, line, endLine, heading, page } = parsed
  const names = [...(projects?.projects.map((p) => p.name) ?? [])].sort((a, b) => b.length - a.length)
  const root = projects?.root ? projects.root.replace(/\\/g, '/').replace(/\/+$/, '') : ''

  if (absolute) {
    const cleanAbs = rawPath.replace(/\\/g, '/').replace(/\/+$/, '')
    if (!root || (cleanAbs !== root && !cleanAbs.startsWith(`${root}/`))) return null
    const relFromRoot = normalizePath(cleanAbs.slice(root.length + 1))
    if (!relFromRoot) return null
    for (const name of names) {
      if (relFromRoot === name) return { project: name }
      if (relFromRoot.startsWith(`${name}/`)) {
        const inner = relFromRoot.slice(name.length + 1)
        return { project: name, path: inner || undefined, line, endLine, heading, page }
      }
    }
    return null
  }

  const rel = normalizePath(rawPath)
  if (!rel) return null

  // If the link explicitly prefixes a known project name (especially useful in Chat mode where currentProject is null)
  if (!currentProject) {
    for (const name of names) {
      if (rel === name) return { project: name }
      if (rel.startsWith(`${name}/`)) {
        return { project: name, path: rel.slice(name.length + 1) || undefined, line, endLine, heading, page }
      }
    }
    return null
  }

  // Inside a Code conversation, relative paths belong to currentProject (or another known project if prefixed)
  if (names.length === 0 || names.includes(currentProject)) {
    return { project: currentProject, path: rel, line, endLine, heading, page }
  }
  return null
}

/** Human-readable tooltip for a resolved DocsTarget. */
export function formatDocsTarget(target: DocsTarget): string {
  const loc = target.path ? `${target.project}/${target.path}` : target.project
  if (target.line) {
    return target.endLine && target.endLine !== target.line
      ? `ファイルで開く: ${loc} (${target.line}〜${target.endLine}行)`
      : `ファイルで開く: ${loc} (${target.line}行)`
  }
  if (target.page) return `ファイルで開く: ${loc} (${target.page}頁)`
  if (target.heading) return `ファイルで開く: ${loc}#${target.heading}`
  return `ファイルで開く: ${loc}`
}
