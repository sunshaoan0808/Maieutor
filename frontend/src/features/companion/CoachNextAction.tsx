import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useLocation, useNavigate } from 'react-router-dom'
import { Button } from '../../ui'
import { getCoachNextAction } from '../../services/coachApi'
import { safeInternalRoute } from '../../app/coachRoutes'
import s from './companion.module.css'

export function CoachNextAction({ userId, onClose }: { userId: number; onClose: () => void }) {
  const { pathname, search } = useLocation()
  const navigate = useNavigate()
  const [requestedRoute, setRequestedRoute] = useState('')
  const routeKey = pathname + search
  const params = new URLSearchParams(search)
  const goalMatch = pathname === '/roadmap' && /^goal:(\d+)$/.exec(params.get('view') ?? '')
  const goalId = goalMatch ? Number(goalMatch[1]) : undefined
  const requested = requestedRoute === routeKey
  const next = useQuery({
    queryKey: ['coach', 'next-action', userId, routeKey],
    enabled: requested,
    retry: false,
    staleTime: 0,
    queryFn: () => getCoachNextAction(goalId),
  })
  const route = safeInternalRoute(next.data?.route)
  return (
    <div className={s.nextAction}>
      {!requested && <Button variant="ghost" size="sm" onClick={() => setRequestedRoute(routeKey)}>查看下一步</Button>}
      {requested && next.isFetching && <span role="status">正在查看学习进度…</span>}
      {requested && next.isError && (
        <Button variant="ghost" size="sm" onClick={() => void next.refetch()}>刷新学习进度</Button>
      )}
      {requested && !next.isFetching && !next.isError && next.data && (
        <>
          <span>{next.data.reason}</span>
          {route && <Button variant="soft" size="sm" onClick={() => { onClose(); navigate(route) }}>{next.data.label}</Button>}
        </>
      )}
    </div>
  )
}
