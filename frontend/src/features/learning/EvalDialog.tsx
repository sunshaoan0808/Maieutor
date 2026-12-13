import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuthStore } from '../../stores/authStore'
import { shortDate } from '../../lib/dates'
import { FeedbackComparison } from './FeedbackComparison'
import { clearEvaluationDraft, DEFAULT_RUBRIC, readEvaluationDraft, saveEvaluationDraft } from './evaluationDraft'
import { CircleCheck, CircleDashed, ClipboardCheck, Lightbulb } from 'lucide-react'
import { Button, Dialog, Field, Input, Notice, Textarea, toast } from '../../ui'
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import { getTaskEvaluations, requestOutputFeedback, type OutputEvalResult } from '../../services/learningApi'
import { getGoalTask, updateGoalTask, type OutputPolicy } from '../../services/goalApi'
import { getInterviewQuestionForNode, type InterviewQuestion } from '../roadmap/interviewQuestionBank'
import { InterviewAssessmentFields } from './InterviewAssessmentFields'
import { InterviewRemediationPanel } from './InterviewRemediationPanel'
import { OutcomeRemediationActions } from './OutcomeRemediationActions'
import { TaskArtifacts } from './TaskArtifacts'
import {
  EMPTY_INTERVIEW_DRAFT, buildInterviewAssessmentInput, clearInterviewCheckDraft,
  isInterviewResult, readInterviewCheckDraft, saveInterviewCheckDraft,
  type InterviewCheckDraft,
} from './interviewAssessmentDraft'
import { submitEvaluationAttempt } from './evalAttempt'
import { EvaluationHistory, EvaluationGrounding } from './EvaluationHistory'
import { ChapterQuizDialog } from './ChapterQuizDialog'
import { getLocale, tr, trf } from '../../i18n'
import { ConceptProgress } from '../../ui/ConceptProgress'
import { notifyTaskCompleted } from '../../services/dailyFeedbackApi'
import { adoptServerTask } from '../../sync/adoptServerTask'
import { syncEngine } from '../../sync/SyncEngine'
import { ApiRequestError, getApiErrorMessage } from '../../services/apiClient'
import s from '../goals/goals.module.css'

function text(zh: string, en: string) {
  return getLocale() === 'en-US' ? en : zh
}

async function syncTask(server: OutputEvalResult['task']) {
  // A delayed local refresh is not a failed submission. Never enqueue a
  // second update for a task the server has already completed.
  if (!server || !await adoptServerTask(server).catch(() => false)) void syncEngine.syncAll()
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
  /** Called on save, independently of coaching. */
  onEvaluated: (result: OutputEvalResult, completed: boolean) => Promise<void> | void
  /** Mark done without an evaluation. */
  onSkip: () => Promise<void> | void
  studySessionId?: number
}) {
  const uid = useAuthStore(state => state.user?.id)
  const navigate = useNavigate()
  const request = useRef(0)
  const edited = useRef(false)
  const recovering = useRef<string | undefined>(undefined)
  const version = useRef(task?._serverVersion)
  const sessionId = useRef(studySessionId)
  const [draftWarning, setDraftWarning] = useState(false)
  const [output, setOutput] = useState('')
  const [rubric, setRubric] = useState(DEFAULT_RUBRIC)
  const [result, setResult] = useState<OutputEvalResult | null>(null)
  const [policy, setPolicy] = useState<OutputPolicy>()
  const [taskStatus, setTaskStatus] = useState(task?.status)
  const [taskTitle, setTaskTitle] = useState(task?.title)
  const [reviewing, setReviewing] = useState(false)
  const [feedbackError, setFeedbackError] = useState('')
  const [saveError, setSaveError] = useState('')
  const [taskFailed, setTaskFailed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [skipping, setSkipping] = useState(false)
  const [history, setHistory] = useState<OutputEvalResult | null>(null)
  const [historyFailed, setHistoryFailed] = useState(false)
  const [quizChapterId, setQuizChapterId] = useState<number | null>(null)
  const [interviewQuestion, setInterviewQuestion] = useState<InterviewQuestion | null>(null)
  const [evaluationMode, setEvaluationMode] = useState<'explanation' | 'interview'>('explanation')
  const [interviewDraft, setInterviewDraft] = useState<InterviewCheckDraft>(EMPTY_INTERVIEW_DRAFT)

  const loadTask = async (taskId: number, identity: number) => {
    try {
      const item = await getGoalTask(taskId)
      if (identity !== request.current) return
      // History can return a newer task (including its completion policy) first.
      if (item.sync_version != null && item.sync_version < (version.current ?? 0)) return
      version.current = item.sync_version ?? version.current
      setTaskStatus(item.status)
      setTaskTitle(item.title)
      // Only a server-confirmed roadmap node can select an interview bank.
      const question = item.planner_origin === 'roadmap' && item.roadmap_node_key
        ? getInterviewQuestionForNode(item.roadmap_node_key) : null
      setPolicy(item.output_policy ?? (item.planner_origin === 'roadmap' ? 'verification' : 'manual'))
      setInterviewQuestion(question)
      if (question && (readInterviewCheckDraft(taskId) || !edited.current)) setEvaluationMode('interview')
      setTaskFailed(false)
    } catch {
      if (identity === request.current) setTaskFailed(true)
    }
  }

  useEffect(() => {
    if (!open) return
    const identity = ++request.current
    const draft = task?._serverId ? readEvaluationDraft(task._serverId) : null
    const oralDraft = task?._serverId ? readInterviewCheckDraft(task._serverId) : null
    edited.current = !!draft || !!oralDraft
    version.current = task?._serverVersion
    recovering.current = draft?.pending_attempt_id
    sessionId.current = recovering.current ? draft?.study_session_id : studySessionId
    const writtenDraft = oralDraft && isInterviewResult(draft?.rubric) ? null : draft
    setOutput(writtenDraft?.output_text ?? '')
    setRubric(writtenDraft?.rubric ?? DEFAULT_RUBRIC)
    setDraftWarning(false)
    setBusy(false)
    setSkipping(false)
    setPolicy(undefined)
    setTaskStatus(task?.status)
    setTaskTitle(task?.title)
    setTaskFailed(false)
    setReviewing(false)
    setFeedbackError('')
    setSaveError('')
    setResult(null)
    setHistory(null)
    setHistoryFailed(false)
    setQuizChapterId(null)
    setInterviewQuestion(null)
    setInterviewDraft(oralDraft ?? EMPTY_INTERVIEW_DRAFT)
    setEvaluationMode('explanation')
    if (task?._serverId) {
      void loadTask(task._serverId, identity)
      void retryHistory()
    }
    return () => { request.current++ }
  }, [open, task?._localId, task?._serverId, uid])

  const retryHistory = async () => {
    if (!task?._serverId) return
    const identity = request.current
    try {
      const rows = await getTaskEvaluations(task._serverId)
      if (identity !== request.current) return
      const latest = rows[0] ?? null
      setHistory(latest)
      if (latest?.task?.sync_version && latest.task.sync_version >= (version.current ?? 0)) {
        version.current = latest.task.sync_version
        if (typeof latest.task.status === 'string') setTaskStatus(latest.task.status)
        if (typeof latest.task.title === 'string') setTaskTitle(latest.task.title)
        if (latest.output_policy) setPolicy(latest.output_policy)
      }
      setHistoryFailed(false)
      // A lost acknowledgement can be recovered by ID, never by guessing
      // from similar text, the task status, or a previous score.
      if (latest?.attempt_id && recovering.current === latest.attempt_id) {
        recovering.current = undefined
        sessionId.current = studySessionId
        clearEvaluationDraft(task._serverId, latest.attempt_id)
        if (isInterviewResult(latest.rubric)) clearInterviewCheckDraft(task._serverId)
        edited.current = false
        void syncTask(latest.task)
      }
      if (!edited.current && latest) {
        setResult(latest)
        setOutput(latest.output_text ?? '')
        setRubric(latest.rubric ?? DEFAULT_RUBRIC)
      }
    } catch {
      if (identity === request.current) setHistoryFailed(true)
    }
  }

  const beginEdit = () => {
    // A late history response must not erase edits, even if localStorage failed.
    if (recovering.current) sessionId.current = studySessionId
    recovering.current = undefined
    edited.current = true
    setSaveError('')
  }
  const updateDraft = (answer: string, criteria: string) => {
    beginEdit()
    setOutput(answer); setRubric(criteria)
    if (task?._serverId) setDraftWarning(!saveEvaluationDraft(task._serverId,
      {output_text: answer, rubric: criteria, study_session_id: sessionId.current}))
  }
  const updateInterviewDraft = (next: InterviewCheckDraft) => {
    beginEdit()
    setInterviewDraft(next)
    if (task?._serverId) setDraftWarning(!saveInterviewCheckDraft(task._serverId, next))
  }
  const revise = (answer = output) => {
    // A restored result may precede the currently active study session.
    if (result?.study_session_id === sessionId.current) sessionId.current = undefined
    request.current++
    setReviewing(false)
    setFeedbackError('')
    setResult(null)
    if (isInterviewResult(result?.rubric) && interviewQuestion) {
      setRubric(DEFAULT_RUBRIC)
      setOutput('')
      setEvaluationMode('interview')
      updateInterviewDraft(EMPTY_INTERVIEW_DRAFT)
      return
    }
    setEvaluationMode('explanation')
    updateDraft(answer, rubric)
  }

  const review = async (saved: OutputEvalResult) => {
    if (!saved.attempt_id || saved.score != null) return
    const identity = request.current
    setReviewing(true)
    setFeedbackError('')
    try {
      const reviewed = await requestOutputFeedback(saved.attempt_id)
      if (identity !== request.current) return
      if (reviewed?.attempt_id !== saved.attempt_id || reviewed.task_id !== saved.task_id || reviewed.score == null) {
        throw new Error('Invalid feedback')
      }
      // An explicit manual completion can race a response from an older task version.
      const merge = (current: OutputEvalResult | null) => (current?.task?.sync_version ?? 0) > (reviewed.task?.sync_version ?? 0)
        ? { ...reviewed, task: current?.task, day_progress: current?.day_progress } : reviewed
      setResult(merge)
      setHistory(merge)
      if ((reviewed.task?.sync_version ?? 0) >= (version.current ?? 0)) {
        if (reviewed.output_policy) setPolicy(reviewed.output_policy)
        if (typeof reviewed.task?.status === 'string') setTaskStatus(reviewed.task.status)
        version.current = reviewed.task?.sync_version ?? version.current
      }
    } catch (error) {
      if (identity !== request.current) return
      setFeedbackError(error instanceof ApiRequestError && error.status === 409 ? error.message
        : text('讲评暂不可用', 'Feedback is temporarily unavailable'))
    } finally {
      if (identity === request.current) setReviewing(false)
    }
  }

  const canEvaluate = task?._serverId != null
  const submit = async () => {
    if (!task?._serverId || busy || skipping || !policy || !version.current) return
    const oral = evaluationMode === 'interview' && !!interviewQuestion
    let assessment: ReturnType<typeof buildInterviewAssessmentInput> | null = null
    if (oral) {
      try { assessment = buildInterviewAssessmentInput(interviewQuestion, interviewDraft) }
      catch (error) { toast.warning(error instanceof Error ? error.message : '请先完成两轮独立回答'); return }
    } else if (!output.trim()) {
      toast.warning('先写下这次的学习产出')
      return
    } else if (Array.from(output).length > 5000 || Array.from(rubric).length > 1000) {
      setSaveError(text('产出最多 5000 字，评估标准最多 1000 字。', 'Use up to 5,000 characters for your work and 1,000 for the rubric.'))
      return
    }
    const identity = ++request.current
    setSaveError('')
    setBusy(true)
    let r: OutputEvalResult
    try {
      r = await submitEvaluationAttempt({
        task_id: task._serverId,
        task_version: version.current,
        output_text: assessment?.output_text ?? output,
        rubric: assessment?.rubric ?? (rubric.trim() || DEFAULT_RUBRIC),
        expected_policy: policy,
        study_session_id: sessionId.current,
      })
    } catch (error) {
      if (identity !== request.current) return
      if (error instanceof DOMException && error.name === 'QuotaExceededError') {
        setSaveError(text('浏览器空间不足，尚未提交。请先复制原答，清理空间后重试。', 'Storage is full. Copy your answer and free some space before submitting.'))
      } else if (error instanceof ApiRequestError && error.status && error.status < 500) {
        setSaveError(error.message)
        if (error.status === 409) void loadTask(task._serverId, identity)
      } else {
        setSaveError(text('提交尚未确认。请保留原答重试，系统会核对同一次提交。', 'Submission not confirmed. Retry with the same answer to check the original submission.'))
      }
      return
    } finally {
      if (identity === request.current) setBusy(false)
    }
    if (identity !== request.current) return
    sessionId.current = recovering.current && studySessionId !== r.study_session_id ? studySessionId : undefined
    recovering.current = undefined
    version.current = r.task?.sync_version ?? version.current
    if (oral) clearInterviewCheckDraft(task._serverId)
    else clearEvaluationDraft(task._serverId, r.attempt_id)
    setDraftWarning(false)
    setHistoryFailed(false)
    setResult(r)
    setHistory(r)
    if (r.output_policy) setPolicy(r.output_policy)
    if (typeof r.task?.status === 'string') setTaskStatus(r.task.status)
    const completed = r.task?.status === 'completed'
    if (completed && r.task_completed_now) notifyTaskCompleted()
    if (r.feedback_status === 'unscored') void review(r)
    await syncTask(r.task)
    if (identity === request.current) await onEvaluated(r, completed)
  }

  // The submitted session has already ended. Complete the task explicitly
  // against its returned version, rather than calling a session's skip action.
  const finishTask = async () => {
    if (!result || !version.current || skipping) return
    const identity = request.current
    setSkipping(true)
    try {
      const updated = await updateGoalTask(result.task_id, { status: 'completed' }, version.current)
      if (identity !== request.current) return
      if (!updated || updated.status !== 'completed') throw new Error(tr('完成任务失败'))
      setTaskStatus('completed')
      version.current = updated.sync_version ?? version.current
      const state = { task: { ...updated, sync_version: version.current }, day_progress: updated.day_progress }
      setResult(current => current && { ...current, ...state })
      setHistory(current => current && { ...current, ...state })
      await syncTask(state.task)
      if (identity === request.current) await onEvaluated({ ...result, ...state }, true)
    } catch (error) {
      if (identity !== request.current) return
      if (error instanceof ApiRequestError && error.status === 409) void loadTask(result.task_id, identity)
      toast.error(getApiErrorMessage(error, tr('完成任务失败')))
    } finally {
      if (identity === request.current) setSkipping(false)
    }
  }

  const skip = async () => {
    setSkipping(true)
    try {
      await onSkip()
      onOpenChange(false)
    } finally {
      setSkipping(false)
    }
  }

  const resultIsInterview = isInterviewResult(result?.rubric)
  const interviewUsedHints = resultIsInterview && !!result?.output_text?.includes('本人声明使用过提示')
  const oralActive = evaluationMode === 'interview' && !!interviewQuestion
  const oralReady = interviewDraft.showFollowup && !!interviewDraft.primary.trim() && !!interviewDraft.followup.trim()
  const completed = taskStatus === 'completed'
  const willComplete = policy === 'submit' && (taskStatus === 'pending' || taskStatus === 'in_progress')
    && !oralActive && !isInterviewResult(rubric.trim())
  const isGraded = result?.score != null
  const oralFeedback = interviewUsedHints
    ? text('本次使用了提示，成绩只用于引导练习和找知识缺口。', 'You used hints. This feedback is for practice only.')
    : result?.score != null && result.score >= 80
      ? text('本次口头回答达到参考阈值，但任务和工程能力尚未验收；还需独立实操、错误用例和隔日复测。', 'Your oral response met the reference score. Verify the work independently with error cases and a delayed retest.')
      : text('本次回答还有知识缺口。可以补学后再换个场景无提示练习。', 'Review the gaps, then try a new scenario without hints.')
  const goalId = typeof result?.task?.goal_id === 'number' ? result.task.goal_id : task?.goal_id
  const feedbackState = feedbackError || (result?.feedback_status === 'unavailable'
    ? text('讲评暂不可用', 'Feedback is temporarily unavailable') : '')

  return (
    <>
    <Dialog
      open={open && quizChapterId == null}
      onOpenChange={value => { if (!busy) onOpenChange(value) }}
      title={result ? text('已提交的产出', 'Submitted work') : oralActive ? '学习成果检测 · 面试问答' : '完成前，讲讲你学到了什么'}
      description={
        result ? undefined : oralActive
          ? '先独立回答知识题和变化场景追问，再查看错因反馈。口头达到 80 分也不自动完成工程验收。'
          : willComplete ? text('用自己的话写下总结。提交后即完成任务，AI 讲评可以稍后查看。', 'Write a summary in your own words. Submit to complete the task and view AI feedback later.')
          : text('先保存原答，再由 AI 讲评。讲评分数仅供参考，不会改变任务状态。', 'Your answer is saved before AI feedback. The suggested score does not change task status.')
      }
      width={38}
      footerStart={
        !result && !completed && !oralActive && (!canEvaluate || (policy && policy !== 'verification')) && (
          <Button variant="ghost" size="sm" loading={skipping} disabled={busy} onClick={() => void skip()}>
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
            <Button variant="ghost" disabled={skipping} onClick={() => revise()}>
              {resultIsInterview ? tr('再答一次（练习）') : tr(isGraded && !result.gaps.length ? '再讲一次，检验理解' : '改一改再评')}
            </Button>
            {!completed && !resultIsInterview && policy === 'manual' && (
              <Button variant="secondary" loading={skipping} onClick={() => void finishTask()}>
                {text('标记任务完成', 'Mark task done')}
              </Button>
            )}
            {result.next_step?.review_at && <Button variant="ghost" onClick={() => {
              onOpenChange(false); navigate('/review')
            }}>{tr('查看复习安排')}</Button>}
            <Button variant="primary" onClick={() => onOpenChange(false)}>
              {completed ? '好' : '先继续学'}
            </Button>
          </div>
        ) : (
          <>
            <Button variant="ghost" disabled={busy} onClick={() => onOpenChange(false)}>
              取消
            </Button>
            <Button variant="primary" icon={<ClipboardCheck />} loading={busy} disabled={!canEvaluate || !policy || !version.current || skipping || (oralActive && !oralReady)} onClick={() => void submit()}>
              {oralActive ? '提交检测' : willComplete ? text('提交并完成', 'Submit and complete') : text('提交并讲评', 'Submit for feedback')}
            </Button>
          </>
        )
      }
    >
      {task && (
        <div className={s.evalTask}>
          {completed ? <CircleCheck aria-hidden /> : <CircleDashed aria-hidden />}
          <strong title={taskTitle}>{taskTitle}</strong>
          {result && <span style={{ flexShrink: 0 }}>{completed ? tr('已完成') : taskStatus === 'in_progress' ? tr('进行中') : tr('待办')}</span>}
        </div>
      )}
      {!canEvaluate && !result && (
        <Notice tone="warning" title="这个任务还没同步">
          同步完成后才能评估。也可以先跳过评估直接完成。
        </Notice>
      )}
      {!result && history && <EvaluationHistory latest={history} onRevise={(answer, previousRubric) => {
        if (history?.study_session_id === sessionId.current) sessionId.current = undefined
        updateDraft(answer, previousRubric ?? rubric)
      }} />}
      {!result && historyFailed && <Notice tone="warning" title={tr('暂时无法读取上次评估，请稍后重试')}
        actions={<Button onClick={() => void retryHistory()}>{tr('重试')}</Button>} />}
      {taskFailed && <Notice tone="warning" title={text('暂时无法确认任务状态。', 'Unable to confirm task status.')}
        actions={<Button onClick={() => task?._serverId && void loadTask(task._serverId, request.current)}>{tr('重试')}</Button>} />}
      {!result && saveError && <p role="alert">{saveError}</p>}
      {draftWarning && <p role="alert">{tr('浏览器未能保存草稿，请暂时不要关闭页面。')}</p>}
      {result ? (
        <div aria-live="polite">
          {!isGraded ? <div data-feedback="result" role="status">
            <strong>{completed ? text('任务已完成', 'Task completed') : text('原答已保存', 'Answer saved')}</strong>
            {reviewing ? text('，正在讲评，可以先离开。', '. Feedback is being prepared. You can leave now.')
              : feedbackState ? text('，', '. ') + feedbackState : text('，未评分。', '. Not graded.')}
            {!reviewing && result.feedback_status && result.attempt_id && (
              <Button size="sm" variant="ghost" onClick={() => void review(result)}>{text('重试讲评', 'Retry feedback')}</Button>
            )}
          </div> : <div className={s.grade} data-feedback="result">
            <div className={s.score}>
              <strong>{result.score}</strong>
              <span>/ 100</span>
            </div>
            <p className={s.gradeText}>
              {resultIsInterview ? oralFeedback
                : text('AI 建议分，仅供改进参考，不代表独立掌握。', 'Suggested AI score for feedback only. Independent mastery has not been verified.')}
            </p>
            {result.verdict && <span
              className={s.seal}
              style={{ ['--seal' as string]: result.gaps.length ? 'var(--mx-warning)' : 'var(--mx-success)' }}
              aria-label={`结论：${result.verdict}`}
            >
              {result.verdict}
            </span>}
          </div>}
          {result.output_text && <details>
            <summary>{text('查看原答', 'View original answer')}</summary>
            <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{result.output_text}</p>
          </details>}
          <div data-feedback="change">
            {isGraded && <p role="status">{tr('本次反馈已保存，下次进入可以继续查看。')}</p>}
            <FeedbackComparison value={result.comparison} />
            {result.next_step?.review_at && <p>{trf('下次复习：{0}', [shortDate(result.next_step.review_at)])}</p>}
            {isGraded && <EvaluationGrounding result={result} />}
            {result.day_progress && <p>{trf('今天已完成 {0}/{1} 项任务', [result.day_progress.done, result.day_progress.total])}</p>}
            {result.progress_after
              ? <ConceptProgress before={result.progress_before} after={result.progress_after}
                title={result.chapter_title ?? undefined} playKey={result.attempt_id ?? `eval-${result.task_id}-${result.created_at}`} />
              : isGraded && <p>{tr('章节掌握情况仍待更多练习与复习验证')}</p>}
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
            {result.evaluation_id && task?._serverId === result.task_id &&
              <TaskArtifacts key={`${uid}:${result.evaluation_id}`} taskId={result.task_id} evaluationId={result.evaluation_id} />}
            {!resultIsInterview && isGraded && result.passed !== true && goalId && result.evaluation_id != null && result.next_actions?.length > 0 && (
              <OutcomeRemediationActions key={'outcome-' + result.evaluation_id}
                goalId={goalId} evaluationId={result.evaluation_id}
                suggestions={result.next_actions} />
            )}
            {isGraded && resultIsInterview && result.evaluation_id != null && (
              <InterviewRemediationPanel key={result.evaluation_id} evaluationId={result.evaluation_id}
                taskId={result.task_id} suggestions={result.next_actions} />
            )}
          </div>
        </div>
      ) : (
        <div className={s.form}>
          {interviewQuestion && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '.5rem' }} role="group" aria-label="学习成果检测方式">
              <Button size="sm" disabled={busy} variant={oralActive ? 'primary' : 'secondary'} onClick={() => setEvaluationMode('interview')}>面试追问检测</Button>
              <Button size="sm" disabled={busy} variant={!oralActive ? 'primary' : 'secondary'} onClick={() => setEvaluationMode('explanation')}>成果复述</Button>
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
              value={output}
              disabled={!canEvaluate || busy}
              placeholder="例如：费曼复盘的关键是用初学者能懂的话讲一遍。讲不顺的地方，就是理解的缺口……"
              onChange={e => updateDraft(e.target.value, rubric)}
            />
          </Field>
          <Field label="评估标准" htmlFor="eval-rubric" hint="用逗号分隔几个维度">
            <Input id="eval-rubric" value={rubric} disabled={!canEvaluate || busy} onChange={e => updateDraft(output, e.target.value)} />
          </Field>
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
