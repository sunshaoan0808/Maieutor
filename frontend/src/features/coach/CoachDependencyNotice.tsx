import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { qk } from '../../app/queryClient'
import { acknowledgeDependencyNotice, getCoachPreferences, type CoachPreferences } from '../../services/coachApi'
import { Button, Dialog, Notice } from '../../ui'
import { tr } from '../../i18n'

// Share an in-flight claim across StrictMode remounts and overlapping surfaces.
const claims = new Map<number, Promise<{ show: boolean }>>()
const shown = new WeakSet<object>()
function claim(userId: number) {
  let pending = claims.get(userId)
  if (!pending) {
    pending = acknowledgeDependencyNotice().finally(() => claims.delete(userId))
    claims.set(userId, pending)
  }
  return pending
}
export function CoachDependencyNotice({ userId }: { userId?: number }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const preferences = useQuery({ queryKey: qk.coachPreferences, queryFn: getCoachPreferences,
    enabled: userId !== undefined, staleTime: 30_000, refetchOnMount: 'always' })
  const due = !!preferences.data?.dependency_notice_due
  const [openFor, setOpenFor] = useState<number | null>(null)
  const [error, setError] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    if (!due || userId === undefined) return
    let active = true
    claim(userId).then(result => {
      if (!active) return
      setError(false)
      qc.setQueryData<CoachPreferences>(qk.coachPreferences, current =>
        current ? { ...current, dependency_notice_due: false } : current)
      if (result.show && !shown.has(result)) { shown.add(result); setOpenFor(userId) }
    }).catch(() => { if (active) setError(true) })
    return () => { active = false }
  }, [due, userId, qc, retry])
  return <>
    {error && due && <Notice>
      {tr('没能读取休息建议，可以重试。')}
      <Button variant="ghost" size="sm" onClick={() => { setError(false); setRetry(value => value + 1) }}>{tr('重试')}</Button>
    </Notice>}
    <Dialog open={userId !== undefined && openFor === userId} onOpenChange={open => { if (!open) setOpenFor(null) }}
      title={tr('给练习留一点时间')}
      description={tr('最近你和教练聊得很多，但学习记录增加得不多。要不要把今天的时间留一部分给练习和复习？')}
      footer={<>
        <Button variant="ghost" onClick={() => setOpenFor(null)}>{tr('知道了')}</Button>
        <Button onClick={() => { setOpenFor(null); navigate('/today') }}>{tr('去今天页')}</Button>
      </>} />
  </>
}
