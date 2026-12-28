// A handoff opens a draft only. Never start a workflow from a URL.
type Handoff = { project: string; task: string; origin: string; title: string }

function receive(): Handoff | null {
  if (!location.hash.startsWith('#/from-journal?')) return null
  const q = new URLSearchParams(location.hash.slice('#/from-journal?'.length))
  const project = q.get('project') ?? ''
  const task = q.get('task') ?? ''
  const title = q.get('title') ?? ''
  const origin = q.get('origin') ?? ''
  if (!project || project.length > 200 || !/^\d+$/.test(task) || title.length > 300) return null
  try {
    const url = new URL(origin)
    if (!['https:', 'http:'].includes(url.protocol) || url.origin !== origin) return null
  } catch { return null }
  history.replaceState(null, '', '#/p/' + encodeURIComponent(project) + '/graph')
  return { project, task, origin, title }
}

let draft = receive()
export const journalDraft = (project: string) => draft?.project === project ? draft : null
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
    const url = new URL(origin)
    if (!['https:', 'http:'].includes(url.protocol) || url.origin !== origin) return null
    const query = new URLSearchParams({ task, project, run, status, omni: location.origin })
    return { origin, href: origin + '/#/omni-result?' + query }
  } catch { return null }
}
