// A handoff opens a draft only. Never start a workflow or send a message from a URL.
type Handoff = { project: string; task: string; origin: string; title: string }
type StockHandoff = { project: string; kind: string; title: string; prompt: string; origin: string }

function validOrigin(origin: string): boolean {
  try {
    const url = new URL(origin)
    return ['https:', 'http:'].includes(url.protocol) && url.origin === origin
  } catch {
    return false
  }
}

function receive(): { task: Handoff | null; stock: StockHandoff | null } {
  if (!location.hash.startsWith('#/from-journal?')) return { task: null, stock: null }
  const q = new URLSearchParams(location.hash.slice('#/from-journal?'.length))
  const mode = q.get('mode') ?? ''
  const project = q.get('project') ?? ''
  const title = q.get('title') ?? ''
  const origin = q.get('origin') ?? ''

  if (mode === 'stock') {
    const body = q.get('body') ?? ''
    const kind = q.get('kind') ?? 'note'
    if (!body.trim() || body.length > 8000 || project.length > 200 || title.length > 300) {
      return { task: null, stock: null }
    }
    if (origin && !validOrigin(origin)) return { task: null, stock: null }
    const targetProject = project || 'core/irom-portfolio'
    const instruction = kind === 'poll'
      ? '以下のネタ帳メモを、自然な日本語の SNS 投稿・アンケート案（標準案と問いかけ案の 2 案）に整形してください。煽りや過剰な絵文字は避けてください。'
      : '以下のネタ帳メモをもとに、Portfolio 向けの簡潔な日本語 Markdown 記事ドラフト（タイトル・要約・見出し構成・本文）を作成してください。'
    const prompt = `${instruction}\n\n---\n${body.trim()}`
    history.replaceState(null, '', '#/p/' + encodeURIComponent(targetProject) + '/chat')
    return { task: null, stock: { project: targetProject, kind, title, prompt, origin } }
  }

  const task = q.get('task') ?? ''
  if (!project || project.length > 200 || !/^\d+$/.test(task) || title.length > 300 || !validOrigin(origin)) {
    return { task: null, stock: null }
  }
  history.replaceState(null, '', '#/p/' + encodeURIComponent(project) + '/graph')
  return { task: { project, task, origin, title }, stock: null }
}

const initial = receive()
let draft = initial.task
let stockDraft = initial.stock

export const journalDraft = (project: string) => (draft?.project === project ? draft : null)

export function consumeStockDraft(): StockHandoff | null {
  const current = stockDraft
  stockDraft = null
  return current
}

export function linkJournal(project: string, run: string) {
  const source = journalDraft(project)
  if (!source) return
  draft = null
  const { task, origin } = source
  try { sessionStorage.setItem('journal.' + run, JSON.stringify({ task, origin })) } catch { /* optional */ }
}

export function journalResult(project: string, run: string, status: string) {
  try {
    const { origin, task } = JSON.parse(sessionStorage.getItem('journal.' + run) || 'null')
    if (!validOrigin(origin)) return null
    const query = new URLSearchParams({ task, project, run, status, omni: location.origin })
    return { origin, href: origin + '/#/omni-result?' + query }
  } catch { return null }
}

export function portfolioDraftUrl(title: string, body: string, category: 'dev' | 'study' | 'memo' = 'dev', summary = ''): string {
  const port = location.port === '10000' ? '3443' : '3000'
  const origin = `${location.protocol}//${location.hostname}:${port}`
  const params = new URLSearchParams({ title: title.slice(0, 180), category, summary: summary.slice(0, 360), body: body.slice(0, 12000) })
  return `${origin}/admin#draft?${params.toString()}`
}
