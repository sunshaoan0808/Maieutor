import { trf } from '../../i18n'
import type { DayProgress } from '../../services/dailyFeedbackApi'
import s from './dailyFeedback.module.css'

export function ProgressTags({ progress }: { progress: DayProgress }) {
  const labels: string[] = []
  if (progress.focus_minutes) labels.push(trf('专注 {0} 分钟', [progress.focus_minutes]))
  else if (progress.pomodoros) labels.push(trf('完成 {0} 个专注', [progress.pomodoros]))
  if (progress.reviews.done) labels.push(trf('复习 {0} 次', [progress.reviews.done]))
  const latest = progress.evaluations.at(-1)
  if (latest) labels.push(latest.score == null
    ? trf('已提交 {0} 次 · 最近一次未评分', [progress.evaluations.length])
    : trf('已提交 {0} 次 · 最近一次 {1} 分', [progress.evaluations.length, latest.score]))
  if (progress.quizzes.length) labels.push(trf('小测 {0} 次 · {1} 分', [progress.quizzes.length, progress.quizzes[progress.quizzes.length - 1].score]))
  return <div className={s.tags}>{labels.map(label => <span key={label}>{label}</span>)}</div>
}

export function ProgressChanges({ progress, max = 3 }: { progress: DayProgress; max?: number }) {
  return <>{progress.mastery_changes.slice(0, max).map(change =>
    <p key={change.name}>{trf('{0} · 掌握度 {1}% → {2}%', [change.name, change.before, change.after])}</p>,
  )}</>
}
