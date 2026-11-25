/** LP2: domain Tasks are the truth; Markdown is a diary and linked view. */
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import { checklistOf, type ChecklistItem } from './planModel'

export interface DayPlanTask {
  key: string
  title: string
  done: boolean
  localId?: string
  documentLine?: number
}

export interface DayPlanContents {
  tasks: DayPlanTask[]
  notes: ChecklistItem[]
  done: number
  total: number
  ratio: number
}

const LINK = /<!-- task:(\d+):v(\d+) -->/

export function dayPlanContents(
  document: string,
  offlineTasks: Pick<OfflineGoalTaskItem, '_localId' | '_serverId' | 'title' | 'status'>[],
): DayPlanContents {
  const linked = checklistOf(document)
  const byServerId = new Map(offlineTasks.filter(task => task._serverId != null)
    .map(task => [task._serverId, task]))
  const seen = new Set<string>()
  const tasks: DayPlanTask[] = []
  const notes: ChecklistItem[] = []
  const lines = document.split('\n')

  for (const line of linked) {
    const marker = lines[line.line]?.match(LINK)
    if (!marker) {
      notes.push(line)
      continue
    }
    const id = Number(marker[1])
    const local = byServerId.get(id)
    const key = local ? 'local:' + local._localId : 'server:' + id
    if (seen.has(key)) continue
    seen.add(key)
    tasks.push({
      key,
      title: local?.title ?? line.title,
      done: local ? local.status === 'completed' : line.done,
      ...(local ? { localId: local._localId } : { documentLine: line.line }),
    })
  }
  for (const task of offlineTasks) {
    const key = 'local:' + task._localId
    if (seen.has(key)) continue
    seen.add(key)
    tasks.push({
      key, title: task.title,
      done: task.status === 'completed',
      localId: task._localId,
    })
  }
  const done = tasks.filter(task => task.done).length
  return { tasks, notes, done, total: tasks.length,
    ratio: tasks.length ? done / tasks.length : 0 }
}
