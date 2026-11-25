import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useAuthStore } from '../../stores/authStore'
import { captureApiSession } from '../../services/sessionScope'
import { claimDayCompletion, dayProgressKey, getDayProgress, TASK_COMPLETED_EVENT, type DayProgress } from '../../services/dailyFeedbackApi'
import { tr, trf } from '../../i18n'
import { useCompanion } from '../companion/companionStore'
import { DayCompleteDialog } from './DayCompleteDialog'
import { ReviewReminderDelivery } from '../notifications/ReviewReminderDelivery'

/** Mounted once in the signed-in shell. Only completion mutations can ask for a claim. */
export function DayCompletionFeedback() {
  const userId = useAuthStore(state => state.user?.id)
  if (!userId) return null
  return <><ReviewReminderDelivery /><AccountDayCompletion key={userId} userId={userId} /></>
}

function AccountDayCompletion({ userId }: { userId: number }) {
  const qc = useQueryClient()
  const orbEnabled = useCompanion(state => state.enabled)
  const [completion, setCompletion] = useState<{ progress: DayProgress; expiresAt: number } | null>(null)
  const [summaryOpen, setSummaryOpen] = useState(false)
  useEffect(() => {
    if (!completion || !orbEnabled || summaryOpen) return
    const { progress, expiresAt } = completion
    const speakWhenReady = () => {
      if (expiresAt <= Date.now()) { observer.disconnect(); return }
      if (document.querySelector('[role="dialog"], [role="alertdialog"]')) return
      observer.disconnect()
      useCompanion.getState().say({
        kind: 'day_completion', day: progress.day, expiresAt,
        title: trf('今天的 {0} 件事都完成了', [progress.tasks_total]),
        body: progress.due_reviews > 0
          ? trf('还有 {0} 项复习到期，可以用几分钟回忆一下。', [progress.due_reviews])
          : tr('可以看看今天的进展，想一想明天从哪开始。'),
        route: null, actionLabel: tr('查看今日小结'),
        openSummary: () => setSummaryOpen(true),
      }, userId)
    }
    const observer = new MutationObserver(speakWhenReady)
    observer.observe(document.body, { childList: true, subtree: true })
    speakWhenReady()
    return () => observer.disconnect()
  }, [completion, orbEnabled, summaryOpen, userId])

  useEffect(() => {
    let busy = false
    let requested = false
    let active = true
    const completed = async () => {
      if (!active) return
      requested = true
      if (busy) return
      busy = true
      const scope = captureApiSession()
      try {
        // A second task may complete while the first GET is in flight.
        while (requested && active) {
          requested = false
          const current = await getDayProgress()
          scope.assertActive()
          if (!active) return
          qc.setQueryData([...dayProgressKey, 'today'], current)
          if (!current.completion_ready || current.tasks_total < 1 || current.tasks_done !== current.tasks_total) continue
          const result = await claimDayCompletion(current.day)
          scope.assertActive()
          if (active && result.claimed && result.progress) {
            setCompletion({ progress: result.progress, expiresAt: Date.now() + 60 * 60_000 })
          }
        }
      } catch {
        // A lost claim response remains at-most-once.
        if (active) void qc.invalidateQueries({ queryKey: dayProgressKey })
      } finally { busy = false }
    }
    window.addEventListener(TASK_COMPLETED_EVENT, completed)
    return () => { active = false; window.removeEventListener(TASK_COMPLETED_EVENT, completed) }
  }, [userId, qc])
  return <DayCompleteDialog progress={summaryOpen ? completion?.progress ?? null : null}
    onClose={() => { setSummaryOpen(false); setCompletion(null) }} />
}
