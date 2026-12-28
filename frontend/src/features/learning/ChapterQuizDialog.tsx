import { FeedbackComparison } from './FeedbackComparison'
import { QuestionDisputePopover } from './QuestionDisputePopover'
import { QuestionScaffoldHint } from './QuestionScaffoldHint'
import { QuestionVariantStrip } from './QuestionVariantStrip'
import {
  submitP1BehaviorFeedback,
  type P1ScaffoldHint,
} from '../../services/questionDistillationApi'
import { MasteryDelta } from '../../ui/MasteryDelta'
import { ConceptProgress } from '../../ui/ConceptProgress'
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Dialog, Notice, Textarea } from '../../ui'
import { getLocale } from '../../i18n'
import { shortDate } from '../../lib/dates'
import { useAuthStore } from '../../stores/authStore'
import { getApiErrorMessage } from '../../services/apiClient'
import { qk, invalidateToday } from '../../app/queryClient'
import {
  addChapterQuizMistakes, getLatestChapterQuiz, getChapterQuiz, saveChapterQuizAnswers, startChapterQuiz, submitChapterQuiz,
  type ChapterQuiz,
} from '../../services/chapterQuizApi'
import s from '../review/review.module.css'

interface StoredAttempt { requestId: string; id?: number; draft?: Record<string, string> }
const storage = {
  read(key: string): StoredAttempt | null {
    try {
      const value = JSON.parse(localStorage.getItem(key) || 'null')
      return value && typeof value.requestId === 'string' ? value : null
    } catch { return null }
  },
  write(key: string, value: StoredAttempt) {
    try { localStorage.setItem(key, JSON.stringify(value)) } catch { /* server persistence remains authoritative */ }
  },
}

export function ChapterQuizDialog({
  open,
  onOpenChange,
  chapterId,
  studySessionId,
  scaffoldHint,
  onRequestScaffoldHint,
  onOptOutScaffoldHint,
}: {
  open: boolean
  onOpenChange: (value: boolean) => void
  chapterId: number
  studySessionId?: number | null
  scaffoldHint?: P1ScaffoldHint | null
  onRequestScaffoldHint?: (skillKey: string, hintIndex: number) => void
  onOptOutScaffoldHint?: (skillKey: string) => void
}) {
  const en = getLocale() === 'en-US'
  const uid = useAuthStore(state => state.user?.id)
  const key = `mnemox.chapter-quiz:user:${uid}:chapter:${chapterId}:session:${studySessionId ?? 'none'}`
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [quiz, setQuiz] = useState<ChapterQuiz | null>(null)
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [index, setIndex] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const identity = useRef<StoredAttempt | null>(null)
  const request = useRef(0)
  const operation = useRef(false)

  const accept = (value: ChapterQuiz, draft?: Record<string, string>) => {
    const restored = value.status === 'ready' ? {...value.answers, ...draft} : value.answers
    setQuiz(value)
    setAnswers(restored)
    identity.current = {requestId: value.attempt_id, id: value.id, draft: restored}
    storage.write(key, identity.current)
    const first = value.questions.findIndex(q => !restored[String(q.index)]?.trim())
    setIndex(first < 0 ? 0 : first)
  }

  const load = async (fresh = false) => {
    const version = ++request.current
    setBusy(true); setError('')
    const stored = fresh ? null : storage.read(key)
    identity.current = stored ?? {requestId: crypto.randomUUID()}
    storage.write(key, identity.current)
    try {
      const recovered = !fresh && !stored?.id ? await getLatestChapterQuiz(chapterId) : null
      if (version !== request.current) return
      const value = recovered ?? (identity.current.id && !fresh
        ? await getChapterQuiz(identity.current.id)
        : await startChapterQuiz(chapterId, identity.current.requestId, studySessionId))
      if (version === request.current) accept(value, !recovered || recovered.attempt_id === stored?.requestId ? stored?.draft : undefined)
    } catch (err) {
      if (version === request.current) setError(getApiErrorMessage(err, en ? 'Could not load the quiz. Retry to recover this attempt.' : '小测加载失败，重试会恢复同一次练习。'))
    } finally { if (version === request.current) setBusy(false) }
  }

  useEffect(() => {
    setQuiz(null); setAnswers({}); setIndex(0)
    if (open && uid) void load()
    return () => { request.current++ }
  // An account/chapter change invalidates all responses from the previous quiz.
  }, [open, key])

  useEffect(() => {
    if (!open || !quiz || !['generating', 'grading'].includes(quiz.status)) return
    let cancelled = false
    const timer = window.setInterval(() => {
      void getChapterQuiz(quiz.id).then(value => {
        if (!cancelled && !['generating', 'grading'].includes(value.status)) accept(value)
      }).catch(() => { /* keep the durable attempt and expose manual retry */ })
    }, 2000)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [open, quiz?.id, quiz?.status])

  const run = async (action: () => Promise<ChapterQuiz>, moveNext = false) => {
    if (operation.current) return
    operation.current = true
    const version = request.current
    setBusy(true); setError('')
    try {
      const value = await action()
      if (version !== request.current) return
      if (moveNext) {
        setQuiz(value)
        setIndex(i => Math.min(i + 1, 2))
      } else accept(value)
      if (value.status === 'completed') {
        void invalidateToday(qc)
      }
    } catch (err) {
      if (version === request.current) setError(getApiErrorMessage(err, en ? 'Could not save. Your answers are preserved; retry.' : '保存失败，答案已保留，请重试。'))
    } finally {
      operation.current = false
      if (version === request.current) setBusy(false)
    }
  }

  const retry = () => {
    if (!quiz) { void load(); return }
    if (quiz.status === 'generation_failed' || quiz.status === 'generating') {
      void run(() => startChapterQuiz(chapterId, quiz.attempt_id, quiz.study_session_id))
    } else if (quiz.status === 'grading_failed' || quiz.status === 'grading') {
      void run(() => submitChapterQuiz(quiz.id, quiz.answers))
    } else void load()
  }

  const updateAnswer = (text: string) => {
    const next = {...answers, [String(index)]: text}
    setAnswers(next)
    if (identity.current) {
      identity.current = {...identity.current, draft: next}
      storage.write(key, identity.current)
    }
  }
  const close = (value: boolean) => {
    if (!value && quiz?.status === 'ready' && !busy) {
      void saveChapterQuizAnswers(quiz.id, answers).catch(() => { /* the account-scoped local draft is retained */ })
    }
    onOpenChange(value)
  }
  const result = quiz?.result
  const question = quiz?.questions[index]
  const missed = result?.items.filter(item => item.verdict !== 'correct') ?? []
  const failed = quiz?.status === 'generation_failed' || quiz?.status === 'grading_failed'
  const pending = quiz?.status === 'generating' || quiz?.status === 'grading'
  const add = (indexes: number[]) => quiz && void run(async () => {
    const value = await addChapterQuizMistakes(quiz.id, indexes)
    void qc.invalidateQueries({queryKey: qk.wrongQuestions})
    return value
  })

  return <Dialog open={open} onOpenChange={close} width={42}
    title={result ? (en ? 'Chapter quiz results' : '章节小测结果') : (en ? 'Chapter quiz · 3 questions' : '章节小测 · 3 道题')}
    description={quiz?.chapter_title}>
    {!result && quiz?.focus_concepts?.length ? <p role="status">{en ? 'Practising your previous gaps: ' : '本次针对上次的薄弱点：'}{quiz.focus_concepts.map(c => c.name).join('、')}</p> : null}
    {result && <FeedbackComparison value={result.comparison} />}
    {error && <Notice tone="danger" title={en ? 'Please retry' : '请重试'} actions={<Button disabled={busy} onClick={retry}>{en ? 'Retry' : '重试'}</Button>}>{error}</Notice>}
    {(busy && !quiz) && <p role="status">{en ? 'Preparing three questions…' : '正在准备 3 道题…'}</p>}
    {(failed || pending) && <Notice tone={failed ? 'warning' : 'ink'} title={failed ? (en ? 'Quiz unavailable for now' : '小测暂时不可用') : (en ? 'Processing this attempt' : '正在处理这次练习')}
      actions={<Button disabled={busy} onClick={retry}>{en ? 'Retry this attempt' : '重试本次练习'}</Button>}>
      {quiz?.status.startsWith('grading') ? (en ? 'Your answers are saved. No result is recorded until grading succeeds.' : '答案已保存，判分成功后才会记录结果。') : (en ? 'No questions or scores are fabricated. You can retry this attempt.' : '本次尚未生成有效题目或分数，可以重试。')}
    </Notice>}
    {quiz?.status === 'ready' && question && <div className={s.qItem}>
      <div className={s.qItemHead}>
        <p>{index + 1} / 3</p>
        {(question.question_source_id ?? question.parent_source_id) ? (
          <QuestionDisputePopover
            sourceId={Number(question.question_source_id ?? question.parent_source_id)}
            disputeState={question.dispute_state}
            disputeNote={question.dispute_note}
            compact
          />
        ) : null}
      </div>
      <h3>{question.question}</h3>
      <QuestionVariantStrip
        isVariant={question.is_variant}
        goal={question.goal}
        changedConditions={question.changed_conditions}
        keptConditions={question.kept_conditions}
        expectedShift={question.expected_shift}
        gradingMode={question.grading_mode}
      />
      <QuestionScaffoldHint
        key={`${quiz.attempt_id}-${question.index}`}
        scaffoldHint={question.scaffold_hint ?? scaffoldHint}
        onRequestHint={(skillKey, hintIndex) => {
          if (onRequestScaffoldHint) {
            onRequestScaffoldHint(skillKey, hintIndex)
          } else {
            void submitP1BehaviorFeedback({ action: 'request_hint', skill_key: skillKey }).catch(() => undefined)
          }
        }}
        onOptOut={skillKey => {
          if (onOptOutScaffoldHint) {
            onOptOutScaffoldHint(skillKey)
          } else {
            void submitP1BehaviorFeedback({ action: 'opt_out_hint', skill_key: skillKey }).catch(() => undefined)
          }
        }}
      />
      <Textarea disabled={busy} autoGrow maxHeight={250} maxLength={500} value={answers[String(index)] ?? ''}
        aria-label={en ? 'Your answer' : '你的回答'} onChange={e => updateAnswer(e.target.value)}
        placeholder={en ? 'Answer in your own words' : '用自己的话回答'} />
      <div className={s.actions}>
        <Button disabled={busy || index === 0} onClick={() => setIndex(i => i - 1)}>{en ? 'Previous' : '上一题'}</Button>
        {index < 2 ? <Button variant="primary" loading={busy} disabled={!answers[String(index)]?.trim()}
          onClick={() => void run(() => saveChapterQuizAnswers(quiz.id, answers), true)}>{en ? 'Save and continue' : '保存并继续'}</Button>
          : <Button variant="primary" loading={busy} disabled={!quiz.questions.every(q => answers[String(q.index)]?.trim())}
            onClick={() => void run(() => submitChapterQuiz(quiz.id, answers))}>{en ? 'Submit answers' : '提交答案'}</Button>}
      </div>
    </div>}
    {result && quiz && <>
      <div data-feedback="result">
        <h3>{result.score} / 100</h3>
        <p>{result.feedback}</p>
        {result.items.map(item => <article key={item.index} className={s.qItem}>
          <div className={s.qItemHead}>
            <h4>{item.verdict === 'correct' ? '✅' : item.verdict === 'partial' ? '🟡' : '❌'} {en ? ({correct: 'Correct', partial: 'Partly correct', wrong: 'Incorrect'}[item.verdict]) : ({correct: '正确', partial: '部分正确', wrong: '不正确'}[item.verdict])} · {item.index + 1}. {item.question}</h4>
            {(item.question_source_id ?? item.parent_source_id) ? (
              <QuestionDisputePopover
                sourceId={Number(item.question_source_id ?? item.parent_source_id)}
                disputeState={item.dispute_state}
                disputeNote={item.dispute_note}
                compact
              />
            ) : null}
          </div>
          <QuestionVariantStrip
            isVariant={item.is_variant}
            goal={item.goal}
            changedConditions={item.changed_conditions}
            keptConditions={item.kept_conditions}
            expectedShift={item.expected_shift}
            revealExpectedShift
            gradingMode={item.grading_mode}
          />
          <p><strong>{en ? 'Your answer' : '你的回答'}：</strong>{item.user_answer}</p>
          <p><strong>{en ? 'Reference points' : '参考要点'}：</strong>{item.reference_answer}</p>
          <p>{item.explanation}</p>
          {item.verdict !== 'correct' && <Button size="sm" disabled={busy || !!quiz.wrong_question_ids[String(item.index)]} onClick={() => add([item.index])}>
            {quiz.wrong_question_ids[String(item.index)] ? (en ? 'Added to wrong questions' : '已加入错题本') : (en ? 'Add to wrong questions' : '加入错题本')}
          </Button>}
        </article>)}
      </div>
      <div data-feedback="change">
        <p>{en ? 'Recorded 3 practice answers.' : '已记录 3 道练习答案。'}</p>
        {result.progress_after
          ? <ConceptProgress before={result.progress_before} after={result.progress_after} playKey={quiz.attempt_id} />
          : <MasteryDelta label={en ? 'Estimated chapter mastery' : '估计章节掌握度'}
          before={result.mastery_before} after={result.mastery_after} modelVersion={result.mastery.model_version}
          reason={result.mastery_reason} coverage={result.mastery.coverage} confidence={result.mastery.confidence}
          observedConcepts={result.mastery.observed_concepts} totalConcepts={result.mastery.total_concepts}
          source={en ? 'This chapter quiz' : '本次章节小测'}
          fallback={en ? 'More practice will help verify chapter mastery.' : '本章掌握情况待更多练习验证。'} />}
        <p>{quiz.next_review_at ? (en ? 'Next review: ' : '下次复习：') + shortDate(quiz.next_review_at)
          : (en ? 'Complete this chapter first to schedule a review.' : '先完成这一章，系统会安排复习。')}</p>
      </div>
      <div data-feedback="next">
        {missed.length > 0 && <>
          <p>{en ? 'Revisit these points, then try again:' : '先补上这些要点，再做一次：'}</p>
          <ul>{missed.map(item => <li key={item.index}>{item.reference_answer}</li>)}</ul>
          <Button disabled={busy || missed.every(item => !!quiz.wrong_question_ids[String(item.index)])}
            onClick={() => add(missed.map(item => item.index))}>{en ? 'Add all missed answers' : '把错题加入错题本'}</Button>
        </>}
        <div className={s.actions}>
          <Button disabled={busy} onClick={() => void load(true)}>{en ? 'Try again' : '再做一次'}</Button>
          <Button variant="primary" onClick={() => { onOpenChange(false); navigate('/today') }}>{en ? 'Back to today' : '回到今天'}</Button>
        </div>
      </div>
    </>}
  </Dialog>
}
