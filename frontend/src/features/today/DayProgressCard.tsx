import { useState, type CSSProperties } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Button, Notice, Tooltip, TooltipProvider } from '../../ui'
import { tr, trf } from '../../i18n'
import { dayProgressKey, getDayProgress, type DayProgress } from '../../services/dailyFeedbackApi'
import { DayCompleteDialog } from './DayCompleteDialog'
import { ProgressChanges, ProgressTags } from './DayProgressDetails'
import s from './dailyFeedback.module.css'

export { ProgressTags } from './DayProgressDetails'

export function useDayProgress(day: 'today' | 'yesterday' = 'today', enabled = true) {
  return useQuery({ queryKey: [...dayProgressKey, day], queryFn: () => getDayProgress(day), enabled, staleTime: 15_000 })
}

/** "今天点亮 N 个知识点" with one dot per concept; new dots pop once per change. */
export function LitConcepts({ progress, max = 12 }: { progress: DayProgress; max?: number }) {
  const concepts = (progress.concepts_lit ?? []).flatMap(group =>
    group.concepts.map(concept => ({ ...concept, chapter: group.chapter_title })))
  const fresh = concepts.filter(concept => concept.new).length
  const key = `mx-lit-row:${progress.day}:${concepts.length}`
  const [play] = useState(() => {
    try {
      if (localStorage.getItem(key)) return false
      localStorage.setItem(key, '1')
      return true
    } catch { return false }
  })
  if (!concepts.length) return null
  return <TooltipProvider><div className={s.lit} data-play={String(play)}>
    <span className={s.litDots} aria-hidden>
      {concepts.slice(0, max).map((concept, i) => <Tooltip key={concept.id} label={<>
        <strong>{concept.name}</strong> · {concept.chapter}
      </>}>
        <i data-new={String(concept.new)} style={{ '--i': i } as CSSProperties} />
      </Tooltip>)}
      {concepts.length > max && <em>+{concepts.length - max}</em>}
    </span>
    <span>{trf('今天点亮 {0} 个知识点', [concepts.length])}
      {fresh > 0 && <span className={s.litFresh}>{' · '}{trf('{0} 个第一次练到', [fresh])}</span>}</span>
  </div></TooltipProvider>
}

export function DayProgressCard({ nextTitle }: { nextTitle?: string }) {
  const [summaryOpen, setSummaryOpen] = useState(false)
  const today = useDayProgress()
  const yesterday = useDayProgress('yesterday', today.isSuccess && !today.data.has_activity)
  const query = today.data?.has_activity ? today : yesterday
  const progress = query.data
  if (today.isError || query.isError) return <Notice title="学习进展暂时没能更新"
    actions={<Button size="sm" onClick={() => void (today.isError ? today.refetch() : query.refetch())}>重试</Button>} />
  if (!progress?.has_activity) return null
  const isToday = progress === today.data
  const complete = isToday && progress.tasks_total > 0 && progress.tasks_done === progress.tasks_total
  return <section className={s.card} aria-label={tr(isToday ? '今天的进展' : '昨天的成果')}>
    <h2 data-feedback="result">{tr(isToday ? '今天的进展' : '昨天的成果')}</h2>
    <ProgressTags progress={progress} />
    <div data-feedback="change">
      <p>{trf('完成 {0} / {1} 件任务', [progress.tasks_done, progress.tasks_total])}</p>
      <LitConcepts progress={progress} />
      <ProgressChanges progress={progress} />
    </div>
    {complete ? <Button variant="soft" size="sm" onClick={() => setSummaryOpen(true)}>{tr('查看今日小结')}</Button>
      : <p data-feedback="next">{isToday ? tr('继续今天的下一件事') : nextTitle
        ? trf('今天从这里接着：{0}', [nextTitle]) : tr('看看今天的安排')}</p>}
    {summaryOpen && complete && <DayCompleteDialog progress={progress} onClose={() => setSummaryOpen(false)} />}
  </section>
}
