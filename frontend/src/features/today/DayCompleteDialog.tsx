import { useState } from 'react'
import { CheckCircle2 } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { Button } from '../../ui/controls'
import { Dialog } from '../../ui/overlays'
import { toast } from '../../ui/toast'
import { tr, trf } from '../../i18n'
import { addDays } from '../../lib/dates'
import { snoozeReviewReminder, type DayProgress } from '../../services/dailyFeedbackApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { ProgressChanges, ProgressTags } from './DayProgressDetails'
import { DayConstellation } from './DayConstellation'
import s from './dailyFeedback.module.css'

export function DayCompleteDialog({ progress, onClose }: { progress: DayProgress | null; onClose: () => void }) {
  const navigate = useNavigate()
  const [snoozing, setSnoozing] = useState(false)
  if (!progress) return null
  const due = progress.due_reviews
  const minutes = (n: number) => Math.max(2, Math.round(n * 1.5))
  const go = (route: string) => { onClose(); navigate(route) }
  const snooze = async () => {
    setSnoozing(true)
    try {
      const result = await snoozeReviewReminder(progress.day)
      if (!result.scheduled) toast.info(result.reason === 'disabled' ? '复习提醒已关闭' : '今天不再提醒，明天继续')
      onClose()
    } catch (error) {
      toast.error(getApiErrorMessage(error, '提醒没能保存，请重试'))
    } finally { setSnoozing(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open) onClose() }}
    title={trf('今天的 {0} 件事都完成了', [progress.tasks_total])} width={36}>
    <div data-feedback="result">
      {progress.concepts_lit?.length
        ? <DayConstellation progress={progress} />
        : <CheckCircle2 className={s.check} aria-hidden />}
      <ProgressTags progress={progress} />
    </div>
    <div data-feedback="change">
      <ProgressChanges progress={progress} max={progress.streak > 1 ? 1 : 2} />
      {progress.streak > 1 && <p>{trf('连续学习 {0} 天', [progress.streak])}</p>}
      {progress.goal_changes.slice(0, 1).map(goal => <p key={goal.goal_id}>
        {trf('{0} · 进度 {1}% → {2}%', [goal.name, goal.before, goal.after])}
      </p>)}
      {!progress.goal_changes.length && <p>{trf('完成 {0} / {1} 件任务', [progress.tasks_done, progress.tasks_total])}</p>}
    </div>
    <div data-feedback="next">
      {due > 0 ? <>
        <p>{tr('做完复习，今天才算真正收尾。现在回忆一遍，比过几天再看省力得多。')}</p>
        <div className={s.actions}>
          <Button variant="primary" onClick={() => go('/review')}>{trf('复习 {0} 项（约 {1} 分钟）', [due, minutes(due)])}</Button>
          <Button variant="secondary" loading={snoozing} onClick={() => void snooze()}>先休息，晚点提醒我</Button>
        </div>
      </> : <>
        <p>{trf('明天要复习 {0} 项，大约 {1} 分钟', [progress.tomorrow_reviews, minutes(progress.tomorrow_reviews)])}</p>
        <div className={s.actions}>
          <Button variant="primary" onClick={onClose}>今天就到这里</Button>
          {progress.tomorrow_task && <Button variant="secondary" onClick={() => go('/plans?date=' + addDays(progress.day, 1))}>
            {trf('预习明天：{0}', [progress.tomorrow_task.title])}
          </Button>}
          <Button variant="ghost" onClick={() => go('/coach?' + new URLSearchParams({
            ask: tr('帮我用三句话总结今天学的内容，并指出最该巩固的一点'),
          }))}>让教练帮我总结今天</Button>
        </div>
      </>}
    </div>
  </Dialog>
}
