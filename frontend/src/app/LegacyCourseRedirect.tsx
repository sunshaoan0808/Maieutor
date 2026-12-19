import { useQuery } from '@tanstack/react-query'
import { Navigate, useSearchParams } from 'react-router-dom'
import { qk } from './queryClient'
import { getCourses } from '../services/courseApi'

interface LegacyCourseRedirectProps {
  /** 落到课程详情的哪个 tab（/goals → learn，/plans → plan，/roadmap → roadmap）。 */
  tab: 'learn' | 'plan' | 'roadmap'
}

/**
 * /goals、/plans、/roadmap 已收拢为课程详情页里的 tabs。
 * 老链接（书签、后端深链、命令面板）保留可用：解析出目标课程后跳到 /courses/:goalId?tab=…
 */
export function LegacyCourseRedirect({ tab }: LegacyCourseRedirectProps) {
  const [params] = useSearchParams()
  const courses = useQuery({ queryKey: qk.courses, queryFn: getCourses, staleTime: 60_000 })

  if (courses.isPending) return null

  const list = courses.data?.courses ?? []
  const requested = Number(params.get('goal'))
  const target = (requested ? list.find(c => c.goal_id === requested) : undefined)
    ?? list.find(c => c.goal_id === courses.data?.primary_goal_id)
    ?? list[0]
  if (!target) return <Navigate to="/courses" replace />

  const next = new URLSearchParams(params)
  next.delete('goal')
  // /roadmap?tab=materials（资料掌握谱深链）保留语义：标题仍是路线 tab，内部初始到 materials
  if (tab === 'roadmap' && params.get('tab') === 'materials') next.set('rm', 'materials')
  else next.delete('rm')
  if (tab === 'learn') next.delete('tab')
  else next.set('tab', tab)

  const qs = next.toString()
  return <Navigate to={`/courses/${target.goal_id}${qs ? `?${qs}` : ''}`} replace />
}
