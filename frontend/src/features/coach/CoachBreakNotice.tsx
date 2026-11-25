import { useEffect, useSyncExternalStore } from 'react'
import { Button, Notice } from '../../ui'
import { tr } from '../../i18n'
import { acknowledgeBreakNotice, breakNoticePending, claimBreakNotice, subscribeCoachActivity } from './coachActivity'

export function CoachBreakNotice({ userId }: { userId?: number }) {
  const pending = useSyncExternalStore(subscribeCoachActivity, () => breakNoticePending(userId), () => false)
  useEffect(() => {
    if (userId === undefined) return
    claimBreakNotice(userId)
    const timer = window.setInterval(() => claimBreakNotice(userId), 30_000)
    return () => window.clearInterval(timer)
  }, [userId])
  if (!pending || userId === undefined) return null
  return <Notice>
    <span role="status">{tr('你已经连续和教练聊了 2 小时，起来活动一下吧。和你对话的是 AI。')}</span>
    <Button variant="ghost" size="sm" onClick={() => acknowledgeBreakNotice(userId)}>{tr('知道了')}</Button>
  </Notice>
}
