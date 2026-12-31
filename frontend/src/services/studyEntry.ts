/** One F1 learning-entry route shared by Today, Goals and plan confirmations. */
export interface StudyTaskLink {
  id: number
  goal_id?: number | null
  parent_task_id?: number | null
  planner_origin?: string | null
  task_type?: string | null
  status?: string | null
  chapter_id?: number | null
  material_id?: number | null
}

export function studyTaskRoute(task: StudyTaskLink): string {
  if (task.planner_origin === 'remediation' && task.parent_task_id) return '/practice/' + task.parent_task_id
  if (task.planner_origin === 'starter_practice') return '/practice/' + task.id
  if (task.status === 'completed') {
    return task.goal_id ? `/goals?goal=${task.goal_id}` : '/goals'
  }
  if (task.task_type === 'review') return '/review'
  // 章节任务统一进课时页：精读器只负责读原文，不再承担第二套「完成本课」流程。
  if (task.chapter_id && task.goal_id) {
    return `/lesson/${task.goal_id}/${task.chapter_id}`
  }
  if (task.chapter_id && task.material_id) {
    return `/materials?id=${task.material_id}&chapter=${task.chapter_id}&task=${task.id}`
  }
  return `/pomodoro?task_id=${task.id}`
}
