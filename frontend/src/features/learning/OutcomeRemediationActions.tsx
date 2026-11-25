import { useEffect, useState } from 'react'
import { Button } from '../../ui'
import { getGoalOutcomePolicy, createBoundedRemediation, type BoundedRemediationResult, type GoalOutcomePolicy } from '../../services/outcomeApi'
import { tr } from '../../i18n'

export function OutcomeRemediationActions({
  goalId, evaluationId, suggestions,
}: {
  goalId: number
  evaluationId: number
  suggestions: string[]
}) {
  const [policy, setPolicy] = useState<GoalOutcomePolicy | null>(null)
  const [selected, setSelected] = useState<string[]>(suggestions.slice(0, 2))
  const [plan, setPlan] = useState<BoundedRemediationResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setSelected(suggestions.slice(0, 2))
    setPlan(null)
    setError('')
    getGoalOutcomePolicy(goalId).then(value => {
      if (active) setPolicy(value)
    }).catch(() => { if (active) setError('无法读取当前目标的验收配置。') })
    return () => { active = false }
  }, [goalId, evaluationId, suggestions])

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
      setError('安排补学失败，请确认目标验收配置已保存，然后重试。')
    } finally {
      setBusy(false)
    }
  }

  if (!policy?.configured && !error) return null
  if (!policy?.configured) return <p role="status">{tr('请先在学习路线中设置本目标的验收方式，再安排补学。')}</p>

  return (
    <section aria-label={tr('少量补学安排')} style={{ display: 'grid', gap: 8, marginTop: 8 }}>
      <strong>{tr('少量补学安排')}</strong>
      <p>{tr('只对本目标添加一到两项小任务，避开繁忙日期；未做完就顺延，不覆盖长期路线。')}</p>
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
          {suggestions.slice(0, 5).map((action, index) => (
            <label key={index} style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
              <input type="checkbox" checked={selected.includes(action)} onChange={() => toggle(action)} />
              <span>{action}</span>
            </label>
          ))}
          <Button variant="secondary" size="sm" disabled={busy || selected.length === 0}
            onClick={() => void schedule()}>
            {busy ? tr('安排中…') : tr('将选中项加入补学日程')}
          </Button>
          {policy.auto_schedule && <p>{tr('该目标已开启自动补学；重复确认不会重复创建任务。')}</p>}
        </>
      )}
      {error && <p role="alert">{tr(error)}</p>}
    </section>
  )
}
