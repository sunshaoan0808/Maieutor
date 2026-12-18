import { useCallback, useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Button, Textarea } from '../../ui'
import { CheckCircle2, Sparkles, Lightbulb, RefreshCw, BookOpen } from 'lucide-react'
import { tr, trf } from '../../i18n'
import {
  getLessonTutor,
  postLessonTutorAction,
  type LessonTutorStatus,
} from './lessonTutorApi'
import { qk } from '../../app/queryClient'
import s from './LessonTutorCard.module.css'

interface LessonTutorCardProps {
  chapterId: number
}

type TurnView = {
  id: number
  role: 'assistant' | 'user'
  kind: 'explain' | 'question' | 'answer' | 'feedback' | 'hint' | 'deep_explain'
  content: string
  verdict: 'pass' | 'partial' | 'fail' | null
  step: number
}

/** 获取显示用的 verdict 文案 */
function verdictLabel(verdict: 'pass' | 'partial' | 'fail' | null): string {
  switch (verdict) {
    case 'pass':
      return tr('过了')
    case 'partial':
      return tr('还差一点')
    case 'fail':
      return tr('再想想')
    default:
      return ''
  }
}

export function LessonTutorCard({ chapterId }: LessonTutorCardProps) {
  const [turns, setTurns] = useState<TurnView[]>([])
  const [status, setStatus] = useState<LessonTutorStatus>('idle')
  const [step, setStep] = useState(1)
  const [totalSteps, setTotalSteps] = useState(3)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [pendingAnswer, setPendingAnswer] = useState<string>('')
  const [pendingAction, setPendingAction] = useState<'start' | 'answer' | 'hint' | 'explain' | null>(null)

  const dialogEndRef = useRef<HTMLDivElement | null>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  // 滚动到底部
  const scrollToBottom = useCallback(() => {
    const el = dialogEndRef.current
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ behavior: 'smooth' })
    }
  }, [])

  // 每次 turns 变化后滚动
  useEffect(() => {
    scrollToBottom()
  }, [turns, scrollToBottom])

  // 初始加载 GET /tutor
  const { data, isError, refetch } = useQuery({
    queryKey: qk.lessonTutor(chapterId),
    queryFn: () => getLessonTutor(chapterId),
    staleTime: 60_000,
    retry: false,
  })

  useEffect(() => {
    if (data) {
      setStatus(data.status)
      setStep(data.step)
      setTotalSteps(data.total_steps)
      setTurns(data.turns.map(t => ({ ...t })))
      setError(null)
    }
  }, [data])

  // 处理错误：保留已有对话，显示重试
  useEffect(() => {
    if (isError) {
      setError(tr('加载教练状态失败，请重试'))
    }
  }, [isError])

  // 发起动作（start / answer / hint / explain）
  const doAction = useCallback(
    async (action: 'start' | 'answer' | 'hint' | 'explain', answer?: string) => {
      setSubmitting(true)
      setError(null)
      setPendingAction(action)
      if (action === 'answer') setPendingAnswer(answer ?? '')

      try {
        await postLessonTutorAction(
          chapterId,
          { action, answer },
          {
            onStage: () => {
              // 思考中：禁用按钮，UI 由 submitting 控制
            },
            onResult: (state) => {
              setStatus(state.status)
              setStep(state.step)
              setTotalSteps(state.total_steps)
              setTurns(state.turns.map(t => ({ ...t })))
              setSubmitting(false)
              setPendingAction(null)
              setPendingAnswer('')
            },
            onError: (message) => {
              setError(message)
              setSubmitting(false)
            },
          },
        )
      } catch (err) {
        const msg = err instanceof Error ? err.message : tr('教练暂时没接上，请稍后再试')
        setError(msg)
        setSubmitting(false)
      }
    },
    [chapterId],
  )

  // 重试：重发上一次 action
  const handleRetry = useCallback(() => {
    if (pendingAction === 'start') {
      doAction('start')
    } else if (pendingAction === 'answer') {
      doAction('answer', pendingAnswer)
    } else if (pendingAction === 'hint') {
      doAction('hint')
    } else if (pendingAction === 'explain') {
      doAction('explain')
    } else if (status === 'idle' || isError) {
      // 首次 GET 失败或 idle 态重试
      refetch()
    }
  }, [pendingAction, pendingAnswer, status, isError, doAction, refetch])

  // 提交回答
  const handleSubmit = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault()
      const value = pendingAnswer.trim()
      if (!value || submitting) return
      doAction('answer', value)
    },
    [pendingAnswer, submitting, doAction],
  )

  // 请求提示
  const handleHint = useCallback(() => {
    if (submitting) return
    doAction('hint')
  }, [submitting, doAction])

  // 展开讲解（长文深度讲解，不改当前答题流程）
  const handleExplain = useCallback(() => {
    if (submitting) return
    doAction('explain')
  }, [submitting, doAction])

  // 开始
  const handleStart = useCallback(() => {
    doAction('start')
  }, [doAction])

  // 处理 textarea 变化
  const handleChange = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setPendingAnswer(e.target.value)
  }, [])

  // Enter 提交 / Shift+Enter 换行
  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault()
        handleSubmit(e as unknown as React.FormEvent)
      }
    },
    [handleSubmit],
  )

  // ===== 渲染区 =====

  // idle 入口态（含 GET 失败）
  const isIdleEntrance = status === 'idle' && turns.length === 0
  if (isIdleEntrance) {
    // isError 是 useQuery 同步返回的，首屏即可显示
    const entranceError = isError ? tr('加载教练状态失败，请重试') : error
    return (
      <section className={s.card} aria-label={tr('教练带学')}>
        <h2 className={s.title}>{tr('教练带学')}</h2>
        <p className={s.subtitle}>{tr('一次只学一个核心机制，答完再进下一个')}</p>
        <div className={s.entrance}>
          <div className={s.entranceIcon} aria-hidden>
            <Sparkles size={24} />
          </div>
          <h3 className={s.entranceTitle}>{tr('开始理解检查')}</h3>
          <p className={s.entranceText}>{tr('共 3 步，每步一个核心机制，答对才进入下一步')}</p>
          <Button
            variant="primary"
            className={s.entranceButton}
            loading={submitting}
            onClick={handleStart}
          >
            {submitting ? tr('教练在想…') : tr('开始理解检查')}
          </Button>
          {entranceError && (
            <div className={s.errorRow} role="alert">
              <span>{entranceError}</span>
              <Button size="sm" variant="secondary" onClick={handleRetry}>
                <RefreshCw size={12} aria-hidden />
                {tr('重试')}
              </Button>
            </div>
          )}
        </div>
      </section>
    )
  }

  // completed 完成态
  if (status === 'completed') {
    return (
      <section className={s.card} aria-label={tr('教练带学')}>
        <h2 className={s.title}>{tr('教练带学')}</h2>
        <div className={s.completed}>
          <div className={s.completedIcon} aria-hidden>
            <CheckCircle2 size={24} />
          </div>
          <h3 className={s.completedTitle}>{tr('本章理解检查通过')}</h3>
          <p className={s.completedText}>
            {tr('三个关键点都过了，可以去做本课自测')}
          </p>
        </div>
      </section>
    )
  }

  // 进行中：awaiting_answer（含恢复态）
  return (
    <section className={s.card} aria-label={tr('教练带学')}>
      <h2 className={s.title}>{tr('教练带学')}</h2>
      <p className={s.progress}>{trf('第 {0}/{1} 步', [step, totalSteps])}</p>

      {/* 对话区 */}
      <div className={s.dialog} role="log" aria-live="polite" aria-label={tr('对话记录')}>
        {turns.map((turn) => {
          const isUser = turn.role === 'user'
          const isAssistant = turn.role === 'assistant'
          const isQuestion = turn.kind === 'question'
          const isHint = turn.kind === 'hint'
          const isFeedback = turn.kind === 'feedback'
          const isDeepExplain = turn.kind === 'deep_explain'

          const bubbleClass = [
            s.bubble,
            isUser ? s.bubbleRight : s.bubbleLeft,
            isUser ? s.bubbleUser : s.bubbleAssistant,
            isQuestion ? s.question : '',
            isHint ? s.hint : '',
            isDeepExplain ? s.deepExplain : '',
          ]
            .filter(Boolean)
            .join(' ')

          return (
            <div key={turn.id} className={bubbleClass}>
              {isAssistant && isFeedback && turn.verdict && (
                <span className={`${s.verdictTag} ${s[turn.verdict]}`}>{verdictLabel(turn.verdict)}</span>
              )}
              {isAssistant && isDeepExplain && (
                <span className={s.deepTag}>{tr('深度讲解')}</span>
              )}
              <p className={s.bubbleText}>{turn.content}</p>
            </div>
          )
        })}
        {/* 等待态占位 */}
        {submitting && (
          <div className={`${s.bubble} ${s.bubbleLeft} ${s.thinking}`} aria-live="polite">
            <span className={s.thinkingDot} aria-hidden />
            {pendingAction === 'explain' ? tr('教练在展开讲解…') : tr('教练在想…')}
          </div>
        )}
        <div ref={dialogEndRef} />
      </div>

      {/* 输入区 */}
      <form onSubmit={handleSubmit} className={s.inputArea}>
        <Textarea
          ref={textareaRef}
          className={s.textarea}
          value={pendingAnswer}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          placeholder={tr('用自己的话回答')}
          maxLength={500}
          disabled={submitting}
          rows={3}
          aria-label={tr('你的回答')}
        />
        <div className={s.buttonRow}>
          <Button
            type="submit"
            variant="primary"
            className={`${s.button} ${s.buttonPrimary}`}
            disabled={submitting || !pendingAnswer.trim()}
          >
            {tr('提交回答')}
          </Button>
          <Button
            type="button"
            variant="secondary"
            className={`${s.button} ${s.buttonSecondary}`}
            disabled={submitting}
            onClick={handleHint}
          >
            <Lightbulb size={14} aria-hidden />
            {tr('给点提示')}
          </Button>
          <Button
            type="button"
            variant="secondary"
            className={`${s.button} ${s.buttonSecondary}`}
            disabled={submitting}
            onClick={handleExplain}
          >
            <BookOpen size={14} aria-hidden />
            {pendingAction === 'explain' && submitting ? tr('讲解中…') : tr('展开讲解')}
          </Button>
        </div>
      </form>

      {/* 错误行 */}
      {error && (
        <div className={s.errorRow} role="alert">
          <span>{error}</span>
          <Button size="sm" variant="secondary" onClick={handleRetry}>
            <RefreshCw size={12} aria-hidden />
            {tr('重试')}
          </Button>
        </div>
      )}
    </section>
  )
}

