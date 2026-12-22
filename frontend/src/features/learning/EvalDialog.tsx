import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuthStore } from '../../stores/authStore'
import { shortDate } from '../../lib/dates'
import { FeedbackComparison } from './FeedbackComparison'
import { clearEvaluationDraft, readEvaluationDraft, saveEvaluationDraft } from './evaluationDraft'
import { CircleCheck, CircleDashed, ClipboardCheck, Lightbulb } from 'lucide-react'
import { Button, Dialog, Field, Input, Notice, Textarea, toast } from '../../ui'
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import { getPilotBoundaryQuestions, getTaskEvaluations, type OutputEvalResult, type PilotBoundaryQuestion, type PilotBoundaryRecord, type PilotCaseRecord } from '../../services/learningApi'
import { getGoalTask } from '../../services/goalApi'
import { getInterviewQuestionForNode, type InterviewQuestion } from '../roadmap/interviewQuestionBank'
import { InterviewAssessmentFields } from './InterviewAssessmentFields'
import { InterviewRemediationPanel } from './InterviewRemediationPanel'
import { OutcomeRemediationActions } from './OutcomeRemediationActions'
import {
  EMPTY_INTERVIEW_DRAFT, buildInterviewAssessmentInput, clearInterviewCheckDraft,
  isInterviewResult, readInterviewCheckDraft, saveInterviewCheckDraft,
  type InterviewCheckDraft,
} from './interviewAssessmentDraft'
import { submitEvaluationAttempt, submitPilotEvaluationAttempt } from './evalAttempt'
import { EvaluationHistory, EvaluationGrounding } from './EvaluationHistory'
import { ChapterQuizDialog } from './ChapterQuizDialog'
import { tr, trf } from '../../i18n'
import { ConceptProgress } from '../../ui/ConceptProgress'
import { notifyTaskCompleted } from '../../services/dailyFeedbackApi'
import { adoptServerTask } from '../../sync/adoptServerTask'
import { syncEngine } from '../../sync/SyncEngine'
import { getApiErrorMessage } from '../../services/apiClient'
import s from '../goals/goals.module.css'

/* Shared F1/F2 evaluation dialog; completion remains server-authoritative. */
const DEFAULT_RUBRIC = '准确性、结构清晰、覆盖关键点、可复述性'
const PASS_SCORE = 80

// 五要素键与中文标签（规范顺序）
const CASE_ELEMENT_KEYS = ['conditions', 'basis', 'inputs', 'validation', 'risks'] as const
const CASE_LABELS: Record<string, string> = {
  conditions: '真实工况',
  basis: '选型依据',
  inputs: '量化输入',
  validation: '验证对照',
  risks: '失效风险与缓解',
}

export function EvalDialog({
  open,
  onOpenChange,
  task,
  onEvaluated,
  onSkip,
  studySessionId,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  task: OfflineGoalTaskItem | null
  /** Called after grading; passed tells whether the task now counts as done. */
  onEvaluated: (result: OutputEvalResult, passed: boolean) => Promise<void> | void
  /** Mark done without an evaluation. */
  onSkip: () => Promise<void> | void
  studySessionId?: number
}) {
  const uid = useAuthStore(state => state.user?.id)
  const navigate = useNavigate()
  const request = useRef(0)
  const edited = useRef(false)
  const version = useRef(task?._serverVersion)
  const sessionId = useRef(studySessionId)
  const [draftWarning, setDraftWarning] = useState(false)
  const [output, setOutput] = useState('')
  const [rubric, setRubric] = useState(DEFAULT_RUBRIC)
  const [result, setResult] = useState<OutputEvalResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [skipping, setSkipping] = useState(false)
  const [pilotGate, setPilotGate] = useState(false)
  const [pilotStage, setPilotStage] = useState<string | null>(null)
  const [boundaryQuestions, setBoundaryQuestions] = useState<PilotBoundaryQuestion[]>([])
  const [boundaryAnswers, setBoundaryAnswers] = useState<Record<string, string>>({})
  const [boundaryBusy, setBoundaryBusy] = useState(false)
  const [boundaryError, setBoundaryError] = useState('')
  const [caseElements, setCaseElements] = useState<Record<string, string>>({})
  const [caseError, setCaseError] = useState('')
  const [history, setHistory] = useState<OutputEvalResult | null>(null)
  const [historyFailed, setHistoryFailed] = useState(false)
  const [quizChapterId, setQuizChapterId] = useState<number | null>(null)
  const [interviewQuestion, setInterviewQuestion] = useState<InterviewQuestion | null>(null)
  const [evaluationMode, setEvaluationMode] = useState<'explanation' | 'interview'>('explanation')
  const [interviewDraft, setInterviewDraft] = useState<InterviewCheckDraft>(EMPTY_INTERVIEW_DRAFT)

  useEffect(() => {
    if (!open) return
    const identity = ++request.current
    const draft = task?._serverId ? readEvaluationDraft(task._serverId) : null
    const oralDraft = task?._serverId ? readInterviewCheckDraft(task._serverId) : null
    edited.current = !!draft || !!oralDraft
    version.current = task?._serverVersion
    sessionId.current = draft?.study_session_id ?? studySessionId
    setOutput(draft?.output_text ?? '')
    setRubric(draft?.rubric ?? DEFAULT_RUBRIC)
    setDraftWarning(false)
    setPilotGate(false)
    setPilotStage(null)
    setBoundaryQuestions(draft?.pilot_boundary_questions ?? [])
    setBoundaryAnswers(draft?.pilot_boundary_answers ?? {})
    setCaseElements(draft?.pilot_case_elements ?? {})
    setBoundaryBusy(false)
    setBoundaryError('')
    setCaseError('')
    setBusy(false)
    setResult(null)
    setHistory(null)
    setHistoryFailed(false)
    setQuizChapterId(null)
    setInterviewQuestion(null)
    setInterviewDraft(oralDraft ?? EMPTY_INTERVIEW_DRAFT)
    setEvaluationMode('explanation')
    let cancelled = false
    if (task?._serverId) {
      // Only server-confirmed roadmap tasks receive the AI application question bank.
      // A matching title alone must never authorize the wrong study track.
      void getGoalTask(task._serverId).then(item => {
        if (cancelled || identity !== request.current) return
        const question = item.planner_origin === 'roadmap' && item.roadmap_node_key
          ? getInterviewQuestionForNode(item.roadmap_node_key) : null
        setInterviewQuestion(question)
        // Solder pilot tasks require passing the evaluation; skipping is disabled.
        // Backend marks whole pilot goals too (legacy tasks may lack node keys).
        setPilotStage(item.roadmap_node_key ?? null)
        setPilotGate(!!item.pilot_gate || !!item.roadmap_node_key?.startsWith('solder-'))
        if (question && (oralDraft || !draft)) setEvaluationMode('interview')
      }).catch(() => { /* Network failure leaves the original evaluation available. */ })
      void getTaskEvaluations(task._serverId).then(rows => {
        if (!cancelled && identity === request.current) {
          const latest = rows[0] ?? null
          setHistory(latest)
          version.current = latest?.task?.sync_version ?? version.current
          if (!edited.current && latest) {
            setResult(latest)
            setOutput(latest.output_text ?? '')
            setRubric(latest.rubric ?? DEFAULT_RUBRIC)
          }
        }
      }).catch(() => { if (!cancelled) setHistoryFailed(true) })
    }
    return () => { cancelled = true; request.current++ }
  }, [open, task?._localId, task?._serverId, uid])

  const retryHistory = async () => {
    if (!task?._serverId) return
    const identity = request.current
    try {
      const rows = await getTaskEvaluations(task._serverId)
      if (identity !== request.current) return
      const latest = rows[0] ?? null
      setHistory(latest)
      version.current = latest?.task?.sync_version ?? version.current
      setHistoryFailed(false)
      if (!edited.current && latest) {
        setResult(latest)
        setOutput(latest.output_text ?? '')
        setRubric(latest.rubric ?? DEFAULT_RUBRIC)
      }
    } catch {
      if (identity === request.current) setHistoryFailed(true)
    }
  }

  const persistDraft = (
    answer: string, criteria: string,
    questions: PilotBoundaryQuestion[] = boundaryQuestions,
    answers: Record<string, string> = boundaryAnswers,
    caseEls: Record<string, string> = caseElements,
  ) => {
    if (!task?._serverId) return
    setDraftWarning(!saveEvaluationDraft(task._serverId, {
      output_text: answer, rubric: criteria, study_session_id: sessionId.current,
      ...(questions.length ? { pilot_boundary_questions: questions } : {}),
      ...(Object.keys(answers).length ? { pilot_boundary_answers: answers } : {}),
      ...(Object.keys(caseEls).length ? { pilot_case_elements: caseEls } : {}),
    }))
  }
  const updateDraft = (answer: string, criteria: string) => {
    edited.current = true
    setOutput(answer); setRubric(criteria)
    persistDraft(answer, criteria)
  }
  const updateBoundaryAnswer = (boundaryType: string, answer: string) => {
    edited.current = true
    const next = { ...boundaryAnswers, [boundaryType]: answer }
    setBoundaryAnswers(next)
    if (boundaryError) setBoundaryError('')
    persistDraft(output, rubric, boundaryQuestions, next)
  }
  const updateCaseElement = (key: string, answer: string) => {
    edited.current = true
    const next = { ...caseElements, [key]: answer }
    setCaseElements(next)
    if (caseError) setCaseError('')
    persistDraft(output, rubric, boundaryQuestions, boundaryAnswers, next)
  }
  const generateBoundaryQuestions = async () => {
    if (!task?._serverId || boundaryBusy) return
    if (!output.trim()) {
      toast.warning('先写下费曼复述，再生成边界追问')
      return
    }
    const identity = request.current
    setBoundaryBusy(true); setBoundaryError('')
    try {
      const questions = await getPilotBoundaryQuestions(task._serverId, output)
      if (identity !== request.current) return
      edited.current = true
      setBoundaryQuestions(questions)
      setBoundaryAnswers({})
      persistDraft(output, rubric, questions, {})
    } catch (error) {
      if (identity === request.current) setBoundaryError(getApiErrorMessage(error, '边界追问生成失败，请稍后重试'))
    } finally {
      if (identity === request.current) setBoundaryBusy(false)
    }
  }
  const resetBoundary = () => {
    setBoundaryQuestions([]); setBoundaryAnswers({}); setBoundaryError('')
  }
  const updateInterviewDraft = (next: InterviewCheckDraft) => {
    edited.current = true
    setInterviewDraft(next)
    if (task?._serverId) setDraftWarning(!saveInterviewCheckDraft(task._serverId, next))
  }
  const revise = (answer = output) => {
    // A restored result may precede the currently active study session.
    if (result?.study_session_id === sessionId.current) sessionId.current = undefined
    setResult(null)
    resetBoundary()
    setCaseElements({})
    edited.current = true
    setOutput(answer); setRubric(rubric)
    persistDraft(answer, rubric, [], {}, {})
  }

  const canEvaluate = task?._serverId != null
  const pilotDefense = pilotStage === 'solder-defense'
  const pilotCase = pilotStage === 'solder-case'
  const submit = async () => {
    if (!task?._serverId) return
    const oral = evaluationMode === 'interview' && !!interviewQuestion
    let assessment: ReturnType<typeof buildInterviewAssessmentInput> | null = null
    if (oral) {
      try { assessment = buildInterviewAssessmentInput(interviewQuestion, interviewDraft) }
      catch (error) { toast.warning(error instanceof Error ? error.message : '请先完成两轮独立回答'); return }
    } else if (!output.trim()) {
      toast.warning('先写下这次的学习产出')
      return
    }
    let boundaryPayload: { boundary_type: string; question: string; answer: string; source_hint?: string | null }[] = []
    if (!oral && pilotDefense) {
      if (boundaryQuestions.length !== 3) {
        const message = '请先点击“生成 3 个边界问题”并作答'
        setBoundaryError(message)
        toast.warning(message)
        return
      }
      if (boundaryQuestions.some(item => !(boundaryAnswers[item.boundary_type] ?? '').trim())) {
        const message = '请先回答全部三个边界问题'
        setBoundaryError(message)
        toast.warning(message)
        return
      }
      setBoundaryError('')
      boundaryPayload = boundaryQuestions.map(item => ({
        boundary_type: item.boundary_type, question: item.question,
        answer: (boundaryAnswers[item.boundary_type] ?? '').trim(),
        source_hint: item.source_hint ?? null,
      }))
    }
    let casePayload: { key: string; answer: string }[] = []
    if (!oral && pilotCase) {
      const missing = CASE_ELEMENT_KEYS.filter(k => !(caseElements[k] ?? '').trim())
      if (missing.length > 0) {
        const message = '请先填写全部五要素：' + missing.map(k => CASE_LABELS[k]).join('、')
        setCaseError(message)
        toast.warning(message)
        return
      }
      if (CASE_ELEMENT_KEYS.some(k => (caseElements[k] ?? '').trim().length < 2)) {
        const message = '五要素作答过短，每项至少 2 字'
        setCaseError(message)
        toast.warning(message)
        return
      }
      setCaseError('')
      casePayload = CASE_ELEMENT_KEYS.map(key => ({ key, answer: (caseElements[key] ?? '').trim() }))
    }
    const identity = request.current
    setBusy(true)
    try {
      const payload = {
        task_id: task._serverId,
        task_version: version.current ?? task._serverVersion ?? 1,
        output_text: assessment?.output_text ?? output,
        rubric: assessment?.rubric ?? (rubric.trim() || DEFAULT_RUBRIC),
        mark_task_completed: !oral,
        ...(sessionId.current != null ? { study_session_id: sessionId.current } : {}),
      }
      // Pilot gates are authoritative: the evaluation itself completes the task
      // when passed, and defense Q&As travel with the same evaluation receipt.
      const r = !oral && pilotGate
        ? await submitPilotEvaluationAttempt({
          ...payload,
          ...(pilotDefense ? { boundary_answers: boundaryPayload } : {}),
          ...(pilotCase ? { case_elements: casePayload } : {}),
        })
        : await submitEvaluationAttempt(payload)
      if (identity !== request.current) return
      sessionId.current = undefined
      version.current = r.task?.sync_version ?? version.current
      if (oral) clearInterviewCheckDraft(task._serverId)
      else clearEvaluationDraft(task._serverId)
      if (r.task) {
        // The evaluation has ALREADY written the task and incremented its
        // version. Adopt it; never queue a second stale If-Match update.
        const adopted = await adoptServerTask(r.task)
        if (!adopted) void syncEngine.syncAll()
      } else {
        void syncEngine.syncAll()
      }
      setResult(r)
      setHistory(r)
      if (!oral && (r.passed ?? (r.score !== null && r.score >= PASS_SCORE))) notifyTaskCompleted()
      // Oral assessment has its own persisted feedback but never finishes the engineering task.
      await onEvaluated(r, !oral && (r.passed ?? (r.score !== null && r.score >= PASS_SCORE)))
    } catch (error) {
      if (identity === request.current) toast.error(getApiErrorMessage(error, '评估失败，请稍后重试'))
    } finally {
      if (identity === request.current) setBusy(false)
    }
  }

  const skip = async () => {
    if (pilotGate) return
    setSkipping(true)
    try {
      await onSkip()
      onOpenChange(false)
    } finally {
      setSkipping(false)
    }
  }

  const passed = result ? (result.passed ?? (result.score !== null && result.score >= PASS_SCORE)) : false
  const resultIsInterview = isInterviewResult(result?.rubric)
  const interviewUsedHints = resultIsInterview && !!result?.output_text?.includes('本人声明使用过提示')
  const oralActive = evaluationMode === 'interview' && !!interviewQuestion
  const oralReady = interviewDraft.showFollowup && !!interviewDraft.primary.trim() && !!interviewDraft.followup.trim()

  return (
    <>
    <Dialog
      open={open && quizChapterId == null}
      onOpenChange={onOpenChange}
      title={result ? '评估结果' : oralActive ? '学习成果检测 · 面试问答' : '完成前，讲讲你学到了什么'}
      description={
        result ? undefined : oralActive
          ? '先独立回答知识题和变化场景追问，再查看错因反馈。口头达到 80 分也不自动完成工程验收。'
          : pilotDefense
            ? '试点验收：先写费曼复述，再回答三类边界追问；AI 综合评分，80 分以上才记为完成（不可跳过）。'
            : pilotCase
              ? '试点验收：填写五要素清单（真实工况、选型依据、量化输入、验证对照、失效风险与缓解），AI 综合评分，80 分以上才记为完成（不可跳过）。'
              : pilotGate
                ? '试点验收：用自己的话讲清楚，AI 按标准打分，80 分以上才记为完成（不可跳过）。'
                : '用自己的话写下这次的产出：要点、推导、例子都可以。AI 会按标准打分，80 分以上记为完成。'
      }
      width={38}
      footerStart={
        !result && !oralActive && !pilotGate && (
          <Button variant="ghost" size="sm" loading={skipping} onClick={() => void skip()}>
            跳过评估，直接完成
          </Button>
        )
      }
      footer={
        result ? (
          <div data-feedback="next" style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
            {task?.chapter_id != null && (
              <Button variant="secondary" onClick={() => setQuizChapterId(task.chapter_id)}>出 3 道题考我</Button>
            )}
            <Button variant="ghost" onClick={() => revise()}>
              {resultIsInterview ? tr('再答一次（练习）') : tr(passed ? '再讲一次，检验理解' : '改一改再评')}
            </Button>
            {result.next_step?.review_at && <Button variant="ghost" onClick={() => {
              onOpenChange(false); navigate('/review')
            }}>{tr('查看复习安排')}</Button>}
            <Button variant="primary" onClick={() => onOpenChange(false)}>
              {passed ? '好' : '先继续学'}
            </Button>
          </div>
        ) : (
          <>
            <Button variant="ghost" onClick={() => onOpenChange(false)}>
              取消
            </Button>
            <Button variant="primary" icon={<ClipboardCheck />} loading={busy} disabled={!canEvaluate || (oralActive && !oralReady)} onClick={() => void submit()}>
              {oralActive ? '提交检测' : '开始评估'}
            </Button>
          </>
        )
      }
    >
      {task && (
        <div className={s.evalTask}>
          <CircleDashed aria-hidden />
          <strong title={task.title}>{task.title}</strong>
        </div>
      )}
      {!canEvaluate && !result && (
        <Notice tone="warning" title="这个任务还没同步">
          同步完成后才能评估。{pilotGate ? '试点任务必须完成验收。' : '也可以先跳过评估直接完成。'}
        </Notice>
      )}
      {!result && history && <EvaluationHistory latest={history} onRevise={(answer, previousRubric) => {
        if (history?.study_session_id === sessionId.current) sessionId.current = undefined
        resetBoundary()
        setCaseElements({})
        edited.current = true
        setOutput(answer); setRubric(previousRubric ?? rubric)
        persistDraft(answer, previousRubric ?? rubric, [], {}, {})
      }} />}
      {!result && historyFailed && <Notice tone="warning" title={tr('暂时无法读取上次评估，请稍后重试')}
        actions={<Button onClick={() => void retryHistory()}>{tr('重试')}</Button>} />}
      {draftWarning && <p role="alert">{tr('浏览器未能保存草稿，请暂时不要关闭页面。')}</p>}
      {result ? (
        <div aria-live="polite">
          <div className={s.grade} data-feedback="result">
            <div className={s.score}>
              <strong>{result.score}</strong>
              <span>/ 100</span>
            </div>
            <p className={s.gradeText}>
              {resultIsInterview
                ? (interviewUsedHints ? '本次使用了提示，成绩只用于引导练习和找知识缺口；尚未通过无提示检测，任务仍进行中。'
                  : passed ? '本次口头回答达到参考阈值，但任务和工程能力尚未验收；还需独立实操、错误用例和隔日复测。'
                  : '本次回答暴露了知识缺口。先根据错因补学，再用不同场景无提示复测；任务仍进行中。')
                : (passed ? '讲清楚了。任务已记为完成，这次产出也会计入资料进度。' : `离 ${PASS_SCORE} 分还差一点。任务保持进行中，补上缺口再评一次。`) }
            </p>
            <span
              className={s.seal}
              style={{ ['--seal' as string]: passed ? 'var(--mx-success)' : 'var(--mx-warning)' }}
              aria-label={`结论：${result.verdict}`}
            >
              {result.verdict}
            </span>
          </div>
          <div data-feedback="change">
            <p role="status">{tr('本次反馈已保存，下次进入可以继续查看。')}</p>
            <FeedbackComparison value={result.comparison} />
            {result.next_step?.review_at && <p>{trf('下次复习：{0}', [shortDate(result.next_step.review_at)])}</p>}
            <EvaluationGrounding result={result} />
            {result.pilot_boundary && <PilotBoundaryReview items={result.pilot_boundary} />}
            {result.pilot_case && <PilotCaseReview items={result.pilot_case} />}
            {result.day_progress && <p>{trf('今天已完成 {0}/{1} 项任务', [result.day_progress.done, result.day_progress.total])}</p>}
            {result.progress_after
              ? <ConceptProgress before={result.progress_before} after={result.progress_after}
                title={result.chapter_title ?? undefined} playKey={result.attempt_id ?? `eval-${result.task_id}-${result.created_at}`} />
              : <p>{tr('章节掌握情况仍待更多练习与复习验证')}</p>}
            {result.concepts && result.concepts.length > 0 && <ul>
              {result.concepts.map(concept => <li key={concept.concept_id}>
                {concept.name} · {tr(({ covered: '讲清了', partial: '部分讲到', missing: '没讲到', wrong: '有错误' })[concept.verdict])}
              </li>)}
            </ul>}
          </div>
          <div className={s.feedback}>
            <FeedbackGroup kind="good" icon={<CircleCheck />} title="做得好的" items={result.strengths} />
            <FeedbackGroup kind="gap" icon={<CircleDashed />} title="还缺的" items={result.gaps} />
            <FeedbackGroup kind="next" icon={<Lightbulb />} title="下一步" items={result.next_actions} />
            {!passed && task?.goal_id && result.evaluation_id != null && result.next_actions?.length > 0 && (
              <OutcomeRemediationActions key={'outcome-' + result.evaluation_id}
                goalId={task.goal_id} evaluationId={result.evaluation_id}
                suggestions={result.next_actions} />
            )}
            {resultIsInterview && result.evaluation_id != null && (
              <InterviewRemediationPanel key={result.evaluation_id} evaluationId={result.evaluation_id}
                taskId={result.task_id} suggestions={result.next_actions} />
            )}
          </div>
        </div>
      ) : (
        <div className={s.form}>
          {interviewQuestion && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '.5rem' }} role="group" aria-label="学习成果检测方式">
              <Button size="sm" variant={oralActive ? 'primary' : 'secondary'} onClick={() => setEvaluationMode('interview')}>面试追问检测</Button>
              <Button size="sm" variant={!oralActive ? 'primary' : 'secondary'} onClick={() => setEvaluationMode('explanation')}>成果复述</Button>
            </div>
          )}
          {oralActive ? (
            <InterviewAssessmentFields question={interviewQuestion} draft={interviewDraft}
              onChange={updateInterviewDraft} disabled={!canEvaluate || busy}/>
          ) : <>
          <Field label="我的产出" htmlFor="eval-output">
            <Textarea
              id="eval-output"
              reading
              autoGrow
              rows={6}
              maxHeight={360}
              maxLength={5000}
              value={output}
              disabled={!canEvaluate}
              placeholder="例如：费曼复盘的关键是用初学者能懂的话讲一遍。讲不顺的地方，就是理解的缺口……"
              onChange={e => updateDraft(e.target.value, rubric)}
            />
          </Field>
          <Field label="评估标准" htmlFor="eval-rubric" hint="用逗号分隔几个维度">
            <Input id="eval-rubric" maxLength={1000} value={rubric} disabled={!canEvaluate} onChange={e => updateDraft(output, e.target.value)} />
          </Field>
          {pilotDefense && (
            <section className={s.boundarySection} aria-label="三边界追问">
              <div className={s.boundaryHead}>
                <div>
                  <strong>三边界追问</strong>
                  <p className={s.boundaryHint}>先写费曼复述，再回答三类边界；这些回答会和复述一起进入验收，80 分以上才记为完成。</p>
                </div>
                {boundaryQuestions.length === 0 ? (
                  <Button type="button" variant="secondary" size="sm" loading={boundaryBusy}
                    disabled={!canEvaluate || busy} onClick={() => void generateBoundaryQuestions()}>
                    生成 3 个边界问题
                  </Button>
                ) : (
                  <Button type="button" variant="ghost" size="sm" loading={boundaryBusy}
                    disabled={busy} onClick={() => void generateBoundaryQuestions()}>
                    换一组
                  </Button>
                )}
              </div>
              {boundaryError && <Notice tone="warning" title={boundaryError} />}
              {boundaryQuestions.length > 0 ? (
                <div className={s.boundaryGrid}>
                  {boundaryQuestions.map((item, index) => (
                    <div key={item.boundary_type} className={s.boundaryCard}>
                      <div className={s.boundaryMeta}>
                        <span className={s.boundaryIndex}>{index + 1}</span>
                        <span>{item.label}</span>
                      </div>
                      <label className={s.boundaryQuestion} htmlFor={`eval-boundary-${item.boundary_type}`}>
                        {item.question}
                      </label>
                      {item.source_hint && <p className={s.boundarySource}>原文依据：{item.source_hint}</p>}
                      <Textarea
                        id={`eval-boundary-${item.boundary_type}`}
                        rows={3}
                        maxHeight={180}
                        maxLength={2000}
                        value={boundaryAnswers[item.boundary_type] ?? ''}
                        disabled={!canEvaluate || busy}
                        placeholder="结合原文回答这个边界条件……"
                        onChange={e => updateBoundaryAnswer(item.boundary_type, e.target.value)}
                      />
                    </div>
                  ))}
                </div>
              ) : (
                !boundaryBusy && <p className={s.boundaryHint}>需要先写下费曼复述，再生成基于本章教材原文的三个边界问题。</p>
              )}
            </section>
          )}
          {pilotCase && (
            <section className={s.boundarySection} aria-label="阶段 4 五要素清单">
              <div className={s.boundaryHead}>
                <div>
                  <strong>阶段 4 五要素清单</strong>
                  <p className={s.boundaryHint}>请逐项填写；每项至少 2 字，最多 2000 字。这些回答会和产出一起进入验收，80 分以上才记为完成。</p>
                </div>
              </div>
              {caseError && <Notice tone="warning" title={caseError} />}
              <div className={s.boundaryGrid}>
                {CASE_ELEMENT_KEYS.map((key, index) => (
                  <div key={key} className={s.boundaryCard}>
                    <div className={s.boundaryMeta}>
                      <span className={s.boundaryIndex}>{index + 1}</span>
                      <span>{CASE_LABELS[key]}</span>
                    </div>
                    <Textarea
                      id={`eval-case-${key}`}
                      rows={3}
                      maxHeight={180}
                      maxLength={2000}
                      value={caseElements[key] ?? ''}
                      disabled={!canEvaluate || busy}
                      placeholder={key === 'conditions' ? '例如：载荷类型、温度循环范围、材料尺寸（至少 2 项具体数值带单位）'
                        : key === 'basis' ? '例如：选择 Coffin-Manson 模型，适用于温度循环疲劳、应力幅低于屈服强度'
                        : key === 'inputs' ? '例如：ΔT=125°C, f=0.1Hz, 层间金属化合物厚度 3μm, 焊点高度 120μm'
                        : key === 'validation' ? '例如：热循环试验 1000 次后开裂率 <5%，仿真寿命与试验偏差 <15%'
                        : '例如：主要失效模式为焊点疲劳开裂，缓解措施为降低应力集中、优化焊点几何'}
                      onChange={e => updateCaseElement(key, e.target.value)}
                    />
                  </div>
                ))}
              </div>
            </section>
          )}
          </>}
        </div>
      )}
    </Dialog>
    {quizChapterId != null && <ChapterQuizDialog
      open={open}
      onOpenChange={value => { if (!value) setQuizChapterId(null) }}
      chapterId={quizChapterId}
    />}
    </>
  )
}

function PilotBoundaryReview({ items }: { items: PilotBoundaryRecord[] }) {
  if (!items.length) return null
  return (
    <section className={s.boundaryReview} aria-label="本次三边界追问记录">
      <h3>本次三边界追问</h3>
      <ol>
        {items.map(item => (
          <li key={item.boundary_type}>
            <div className={s.boundaryMeta}>
              <span>{item.label ?? item.boundary_type}</span>
            </div>
            <p className={s.boundaryQuestion}>{item.question}</p>
            {item.source_hint && <p className={s.boundarySource}>原文依据：{item.source_hint}</p>}
            <p className={s.boundaryAnswer}><strong>我的回答：</strong>{item.answer}</p>
          </li>
        ))}
      </ol>
    </section>
  )
}

function PilotCaseReview({ items }: { items: PilotCaseRecord[] }) {
  if (!items.length) return null
  return (
    <section className={s.boundaryReview} aria-label="本次五要素清单记录">
      <h3>阶段 4 五要素清单</h3>
      <ol>
        {items.map((item, index) => (
          <li key={item.key}>
            <div className={s.boundaryMeta}>
              <span className={s.boundaryIndex}>{index + 1}</span>
              <span>{item.label}</span>
            </div>
            <p className={s.boundaryAnswer}><strong>我的回答：</strong>{item.answer}</p>
          </li>
        ))}
      </ol>
    </section>
  )
}

function FeedbackGroup({ kind, icon, title, items }: { kind: 'good' | 'gap' | 'next'; icon: React.ReactNode; title: string; items: string[] }) {
  if (!items?.length) return null
  return (
    <section className={s.feedbackGroup} data-kind={kind}>
      <h3>
        {icon}
        {title}
      </h3>
      <ul>
        {items.map((it, i) => (
          <li key={i}>{it}</li>
        ))}
      </ul>
    </section>
  )
}
