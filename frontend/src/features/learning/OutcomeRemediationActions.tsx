import { useEffect, useMemo, useState } from 'react'
import { Button } from '../../ui'
import { getGoalOutcomePolicy, createBoundedRemediation, type BoundedRemediationResult, type GoalOutcomePolicy } from '../../services/outcomeApi'
import { getLocale, tr } from '../../i18n'

export function OutcomeRemediationActions({
  goalId, evaluationId, suggestions,
}: {
  goalId: number
  evaluationId: number
  suggestions: string[]
}) {
  const [policy, setPolicy] = useState<GoalOutcomePolicy | null>(null)
  // Match the bounded scheduler's normalized task labels. Keep the full
  // feedback available above, including suggestions too short to schedule.
  const options = useMemo(() => Array.from(new Set(suggestions.map(action =>
    Array.from(action.trim().replace(/\s+/g, ' ')).slice(0, 180).join('')
  ).filter(action => Array.from(action).length >= 3))).slice(0, 5), [suggestions])
  const [selected, setSelected] = useState<string[]>(options.slice(0, 2))
  const [plan, setPlan] = useState<BoundedRemediationResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const en = getLocale() === 'en-US'
  const unavailable = en ? 'Could not load the schedule. You can keep studying.' : '暂时无法读取补学安排，可以继续学习。'

  useEffect(() => {
    let active = true
    setPolicy(null)
    if (!options.length) return
    setSelected(options.slice(0, 2))
    setPlan(null)
    setError('')
    getGoalOutcomePolicy(goalId).then(value => {
      if (active) setPolicy(value)
    }).catch(() => { if (active) setError(unavailable) })
    return () => { active = false }
  }, [goalId, evaluationId, options, unavailable])

  const toggle = (action: string) => {
    setSelected(previous => previous.includes(action) ? previous.filter(item => item !== action)
      : previous.length < 2 ? [...previous, action] : previous)
  }

  const schedule = async () => {
    if (selected.length < 1) return
    setBusy(true)
    setError('')
    try {
      const answer = await createBoundedRemediation(evaluationId, selected)
      setPlan(answer)
    } catch {
      setError(en ? 'Could not confirm the schedule. Please retry.' : '补学安排未确认，请重试。')
    } finally {
      setBusy(false)
    }
  }

  if (!policy) return error ? <p role="status">{error}</p> : null
  const summary = en
    ? `Optional: add ${selected.length || '1–2'} selected tasks and one retest ${policy.retest_delay_days} days after the last task.`
    : `可选：添加选中的 ${selected.length || '1～2'} 项补学任务，并在最后一项之后 ${policy.retest_delay_days} 天安排一次复测。`

  return (
    <section aria-label={tr('少量补学安排')} style={{ display: 'grid', gap: 8, marginTop: 8 }}>
      <strong>{tr('少量补学安排')}</strong>
      {plan ? (
        <div role="status">
          {plan.reason === 'assessment_passed' ? tr('本次已通过，无需新增补学任务。') : (
            <>
              <p>{tr('安排结果：')}{plan.created.length} {tr('项新增')}，{plan.existing.length} {tr('项已存在')}</p>
              <ul>{[...plan.existing, ...plan.created].map(task => (
                <li key={task.id}>{task.planned_date} · {task.title}</li>
              ))}</ul>
              {plan.retest && <p>{tr('建议变式复测日期：')}{plan.retest.due_date}</p>}
            </>
          )}
        </div>
      ) : (
        <>
          <p>{summary}</p>
          {options.map((action, index) => (
            <label key={index} style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
              <input type="checkbox" disabled={busy} checked={selected.includes(action)} onChange={() => toggle(action)} />
              <span>{action}</span>
            </label>
          ))}
          <Button variant="secondary" size="sm" disabled={busy || selected.length === 0}
            onClick={() => void schedule()}>
            {busy ? tr('安排中…') : tr('将选中项加入补学日程')}
          </Button>
        </>
      )}
      {error && <p role="alert">{tr(error)}</p>}
    </section>
  )
}
