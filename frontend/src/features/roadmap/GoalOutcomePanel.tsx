import { useEffect, useState } from 'react'
import {
  getGoalOutcomePolicy, saveGoalOutcomePolicy, getGoalOutcomeRetests,
  submitOutcomeRetest, attachOutcomeRetestReview,
  type GoalOutcomePolicy, type GoalAssessmentMode, type OutcomeRetest,
} from '../../services/outcomeApi'
import { Button } from '../../ui'
import { PracticeAnswer } from '../learning/PracticeAnswer'
import { updateGoalTask } from '../../services/goalApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { listMaterials, type MaterialItem } from '../../services/materialApi'
import { tr } from '../../i18n'
import s from './goalOutcome.module.css'

const choices: Array<{ value: GoalAssessmentMode; label: string; description: string }> = [
  { value: 'goal_based', label: '按目标自行验收', description: '依据本目标的实际结果和你提供的验收标准，不预设面试。' },
  { value: 'interview', label: '求职 / 面试检验', description: '以目标岗位和面试资料检验原理与场景，不替代代码实操。' },
  { value: 'past_exam', label: '考研 / 升学真题', description: '优先用目标关联资料中有答案的真题进行延迟复测。' },
  { value: 'source_based', label: '资料 / 题库检验', description: '按你提供的教材、题库或阅读材料进行核对。' },
  { value: 'practice', label: '项目 / 技能实践', description: '以实际任务和可复现的实践证据为主，口头评分不算工程验收。' },
]

const masteryLabels: Record<string, string> = {
  source_required: '待关联真实题目 / 来源',
  retest_pending: '待复测或独立复核',
  needs_more_practice: '复测仍有不足，继续补学',
  guided_practice: '提示下完成，不算独立通过',
  goal_assessment_verified: '独立复测通过，已按题库答案核对',
  provisional_needs_independent_evidence: '初步通过，仍需独立实践证据',
}

type RetestProps = { value: OutcomeRetest; onChange: () => void | Promise<unknown> }

export function RetestItem(props: RetestProps) {
  const { value } = props
  const identity = [value.id, value.question_id, value.source_ref?.revision, value.suggested_question?.revision].join('/')
  return <RetestForm key={identity} {...props} />
}

function RetestForm({ value, onChange }: RetestProps) {
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')
  const [withoutHints, setWithoutHints] = useState(false)
  const [linkedEvaluation, setLinkedEvaluation] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const due = value.readiness ? value.readiness.ready
    : value.due_date <= new Date().toISOString().slice(0, 10)
  const retestDue = value.readiness?.effective_due_date || value.due_date
  const prompt = value.question_text || value.suggested_question?.question_text
  const answered = ['passed', 'failed', 'awaiting_review'].includes(value.status)

  async function submitAnswer() {
    setBusy(true)
    setError('')
    try {
      await submitOutcomeRetest(value.id, answer.trim(), withoutHints, prompt ? undefined : question, value.suggested_question)
      await onChange()
    } catch (cause) {
      setError(getApiErrorMessage(cause, '复测提交失败；请检查日期、题目来源和回答。'))
    } finally { setBusy(false) }
  }

  async function completeRemediation(id: number, version: number) {
    setBusy(true)
    setError('')
    try {
      await updateGoalTask(id, { status: 'completed' }, version)
      await onChange()
    } catch (cause) {
      setError(getApiErrorMessage(cause, '补学状态未更新，请刷新后重试。'))
    } finally { setBusy(false) }
  }

  async function reviewAnswer() {
    const id = Number(linkedEvaluation)
    if (!Number.isInteger(id) || id < 1) return
    setBusy(true)
    setError('')
    try {
      await attachOutcomeRetestReview(value.id, id)
      await onChange()
    } catch {
      setError('关联评估失败；评估必须属于当前任务、针对同一份回答且发生在复测到期之后。')
    } finally { setBusy(false) }
  }

  return (
    <div className={s.retest}>
      <div className={s.retestHeader}>
        <strong>{tr('延迟复测')} · {retestDue}</strong>
        <span>{tr(masteryLabels[value.mastery_status] || value.mastery_status)}</span>
      </div>
      {value.readiness?.reason === 'remediation_unfinished' && !answered &&
        <p className={s.note}>{tr('补学任务还没完成；它们会顺延，完成后再安排复测。')}</p>}
      {value.readiness?.reason === 'retest_not_due' && !answered &&
        <p className={s.note}>{tr('补学已经完成，正在等待间隔复测日期。')}</p>}
      {!answered && value.readiness?.tasks?.map(task => !task.completed && <div key={task.id} className={s.remedy}>
        <span>{task.title}</span>
        <Button size="sm" disabled={busy} onClick={() => void completeRemediation(task.id, task.sync_version)}>
          {tr('完成这项补学')}
        </Button>
      </div>)}
      {due && !answered && value.suggested_question && <p className={s.note}>{tr('题库有可用的新题，请按当前题面作答。')}</p>}
      {(due || answered) && prompt && <p>{prompt}</p>}
      {!answered && due && (
        <>
          {!prompt && <label className={s.field}>
            {tr('本目标的另一道题 / 新场景（来自你的资料）')}
            <textarea value={question} onChange={e => setQuestion(e.target.value)} rows={2}
              placeholder={tr('请粘贴真实的变式题或新的实践任务；系统不会虚构标准答案。')} />
          </label>}
          <PracticeAnswer options={value.suggested_question?.options ?? value.source_ref?.options} label="你的独立回答 / 实操结果"
            value={answer} onChange={setAnswer} disabled={busy} placeholder="先独立完成，再提交；主观题仍需进一步验证。" />
          <label className={s.checkbox}>
            <input type="checkbox" checked={withoutHints} onChange={e => setWithoutHints(e.target.checked)} />
            {tr('本次没有使用提示、答案或 AI 协助')}
          </label>
          <Button variant="secondary" size="sm" onClick={() => void submitAnswer()}
            disabled={busy || !due || !answer.trim() || (!prompt && question.trim().length < 12)}>
            {busy ? tr('提交中…') : due ? tr('提交复测回答') : tr('未到复测日期')}
          </Button>
        </>
      )}
      {value.status === 'awaiting_review' && (
        <div className={s.review}>
          <span>{tr('主观回答仅保存证据，不能自动判为掌握。使用本任务的评估功能生成独立评分后，可关联评估记录。')}</span>
          <label className={s.field}>
            {tr('评估记录 ID')}
            <input inputMode="numeric" value={linkedEvaluation} onChange={e => setLinkedEvaluation(e.target.value)} />
          </label>
          <Button variant="secondary" size="sm" disabled={busy || !linkedEvaluation}
            onClick={() => void reviewAnswer()}>{tr('关联独立评估')}</Button>
        </div>
      )}
      {answered && value.response_text && <p>{tr('你的复测原答')} · {value.response_text}</p>}
      {answered && <p role="status" className={s.note}>
        {value.response_score != null ? tr('本次评分：') + value.response_score + '/100 · ' : ''}
        {tr('证据类型：')} {value.evidence_quality === 'answer_key' ? tr('题库答案核对') : value.evidence_quality === 'ai_assessed' ? tr('AI 评估') : tr('待验证')}
      </p>}
      {error && <p role="alert" className={s.error}>{tr(error)}</p>}
    </div>
  )
}

export function GoalOutcomePanel({ goalId }: { goalId: number }) {
  const [policy, setPolicy] = useState<GoalOutcomePolicy | null>(null)
  const [retests, setRetests] = useState<OutcomeRetest[]>([])
  const [materials, setMaterials] = useState<MaterialItem[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [settingsExpanded, setSettingsExpanded] = useState(false)

  const reloadRetests = async () => setRetests(await getGoalOutcomeRetests(goalId))
  useEffect(() => {
    let live = true
    setPolicy(null)
    setRetests([])
    setError('')
    Promise.all([getGoalOutcomePolicy(goalId), getGoalOutcomeRetests(goalId)]).then(([info, rows]) => {
      if (live) { setPolicy(info); setRetests(rows) }
    }).catch(() => { if (live) setError('学习验收配置暂时无法读取。') })
    listMaterials(100).then(docs => { if (live) setMaterials(docs) }).catch(() => {
      // A temporary materials-list issue must not block assessment settings.
    })
    return () => { live = false }
  }, [goalId])

  async function save() {
    if (!policy) return
    setBusy(true)
    setError('')
    setSuccess('')
    try {
      const { mode, source_material_id, auto_schedule, daily_remediation_limit, retest_delay_days } = policy
      const confirmed = await saveGoalOutcomePolicy(goalId, {
        mode, source_material_id, auto_schedule, daily_remediation_limit, retest_delay_days,
      })
      setPolicy(confirmed)
      setSuccess('当前学习目标的验收方式已保存。')
    } catch {
      setError('保存验收配置失败；请稍后重试。')
    } finally { setBusy(false) }
  }

  if (!policy) return <section className={s.panel} aria-label={tr('目标驱动验收')}>
    <strong>{tr('目标驱动验收')}</strong>
    {error && <p role="alert">{tr(error)}</p>}
  </section>

  return (
    <section className={s.panel} aria-label={tr('目标驱动验收')}>
      <header className={s.head}>
        <div>
          <h3>{tr('学习验收')}</h3>
          <p>{tr(choices.find(item => item.value === policy.mode)?.label || '按目标自行验收')} · {tr('每天最多补学')} {policy.daily_remediation_limit} {tr('项')} · {policy.retest_delay_days} {tr('天后复测')}{retests.length > 0 ? ` · ${retests.length} ${tr('条复测记录')}` : ''}</p>
        </div>
        <button type="button" className={s.settingsToggle} aria-expanded={settingsExpanded}
          onClick={() => setSettingsExpanded(open => !open)}>
          {settingsExpanded ? tr('收起设置') : tr('调整验收规则')}
        </button>
      </header>
      {settingsExpanded && <>
      <p className={s.note}>{tr('不同学习目标使用不同的题目和证据；面试题不是全平台默认标准。')}</p>
      <div className={s.grid}>
        <label className={s.field}>
          {tr('本目标的验收方式')}
          <select value={policy.mode} onChange={e => setPolicy({ ...policy, mode: e.target.value as GoalAssessmentMode })}>
            {choices.map(item => <option key={item.value} value={item.value}>{tr(item.label)}</option>)}
          </select>
          <small>{tr(choices.find(item => item.value === policy.mode)?.description || '')}</small>
        </label>
        <label className={s.field}>
          {tr('本目标的题目来源资料')}
          <select value={policy.source_material_id ?? ''}
            onChange={e => setPolicy({ ...policy, source_material_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">{tr('使用学习目标关联的资料')}</option>
            {materials.map(material => <option key={material.id} value={material.id}>{material.title}</option>)}
          </select>
          <small>{tr(!policy.source_material_id && (policy.mode === 'past_exam' || policy.mode === 'source_based')
            ? '要按题库答案计分，请在上方明确选择一份资料。'
            : '考研/升学请先导入自己的真题，系统只核对真实题库已有的参考答案。')}</small>
        </label>
        <label className={s.field}>
          {tr('每天最多补学')}
          <select value={policy.daily_remediation_limit}
            onChange={e => setPolicy({ ...policy, daily_remediation_limit: Number(e.target.value) as 1 | 2 })}>
            <option value={1}>{tr('1 项')}</option><option value={2}>{tr('2 项')}</option>
          </select>
          <small>{tr('已有补学没做完就接着做；原学习路线不被覆盖。')}</small>
        </label>
        <label className={s.field}>
          {tr('补学后延迟复测')}
          <select value={policy.retest_delay_days}
            onChange={e => setPolicy({ ...policy, retest_delay_days: Number(e.target.value) })}>
            {[1, 2, 3, 4, 5, 7].map(days => <option key={days} value={days}>{days} {tr('天')}</option>)}
          </select>
        </label>
        <label className={s.checkbox}>
          <input type="checkbox" checked={policy.auto_schedule}
            onChange={e => setPolicy({ ...policy, auto_schedule: e.target.checked })} />
          {tr('低分评估后自动安排少量补学（可关闭）')}
        </label>
      </div>
      <div className={s.actions}>
        <Button variant="secondary" size="sm" loading={busy} onClick={() => void save()}>{tr('保存本目标验收设置')}</Button>
        {success && <span role="status">{tr(success)}</span>}
        {error && <span role="alert" className={s.error}>{tr(error)}</span>}
      </div>
      </>}
      {retests.length > 0 && <details className={s.retests} open={retests.some(item =>
        !['passed', 'failed', 'awaiting_review'].includes(item.status) &&
        (item.readiness?.ready ?? item.due_date <= new Date().toISOString().slice(0, 10))
      )}>
        <summary>{tr('待复测与历史证据')} · {retests.length}</summary>
        <h4>{tr('复测记录')}</h4>
        <p className={s.note}>{tr('复测不等于机械重复同一道题。考研用已导入的另一道真题，实践类目标使用新的真实场景或任务。')}</p>
        {retests.length === 0 ? <p className={s.note}>{tr('尚无复测记录；评估发现错误后将依照当前设置安排。')}</p>
          : retests.map(item => <RetestItem key={item.id} value={item} onChange={reloadRetests} />)}
      </details>}
    </section>
  )
}
