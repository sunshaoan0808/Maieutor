import { useEffect, useMemo, useState } from 'react'
import { Check, ChevronRight, Eye, RotateCcw } from 'lucide-react'
import { Button, ProgressBar } from '../../ui'
import type {
  H5PBlanksParams,
  H5PMultiChoiceParams,
  H5POverallFeedback,
  H5PPlayerProps,
  H5PQuestion,
  H5PTrueFalseParams,
} from './types'
import s from './H5PPlayer.module.css'

type Phase = 'idle' | 'checked' | 'revealed'

interface QState {
  selected: number[]
  values: string[]
  phase: Phase
  correct: boolean
  blankResults: boolean[]
}

const emptyState = (): QState => ({
  selected: [],
  values: [],
  phase: 'idle',
  correct: false,
  blankResults: [],
})

interface NormalizedSet {
  isSet: boolean
  questions: H5PQuestion[]
  intro: string
  progressText: string
  passPercent: number
  overallFeedback: H5POverallFeedback[]
}

function stripTags(text: string): string {
  return text.replace(/<[^>]*>/g, '')
}

function inferLibrary(params: Record<string, unknown>): string {
  if (typeof params.statement === 'string') return 'H5P.TrueFalse'
  if (Array.isArray(params.answers)) return 'H5P.MultiChoice'
  if (typeof params.text === 'string') return 'H5P.Blanks'
  return ''
}

function normalize(content: Record<string, unknown>): NormalizedSet {
  const meta = {
    intro: typeof content.intro === 'string' ? content.intro : '',
    progressText:
      typeof content.progressText === 'string' && content.progressText
        ? content.progressText
        : '第 @current / @total 题',
    passPercent: typeof content.passPercent === 'number' ? content.passPercent : 60,
    overallFeedback: Array.isArray(content.overallFeedback)
      ? (content.overallFeedback as H5POverallFeedback[])
      : [],
  }
  if (Array.isArray(content.questions) && content.questions.length > 0) {
    const questions = (content.questions as H5PQuestion[]).map(q => {
      const params = (q?.params ?? {}) as Record<string, unknown>
      return {
        library: typeof q?.library === 'string' && q.library ? q.library : inferLibrary(params),
        params,
      }
    })
    return { isSet: true, questions, ...meta }
  }
  // 单题：{library, params} 或直接是 params 对象
  const wrapped =
    content.params && typeof content.params === 'object' && !Array.isArray(content.params)
      ? (content.params as Record<string, unknown>)
      : null
  const params = wrapped ?? content
  let library = typeof content.library === 'string' ? content.library : ''
  if (!library) library = inferLibrary(params)
  if (library) {
    return { isSet: false, questions: [{ library, params }], ...meta }
  }
  return { isSet: false, questions: [], ...meta }
}

type BlankPart = { type: 'text'; text: string } | { type: 'blank'; answers: string[] }

function parseBlanks(template: string): BlankPart[] {
  const parts: BlankPart[] = []
  let buf = ''
  let i = 0
  while (i < template.length) {
    const ch = template[i]
    if (ch === '\\' && template[i + 1] === '*') {
      buf += '*'
      i += 2
      continue
    }
    if (ch === '*') {
      const end = template.indexOf('*', i + 1)
      if (end > i + 1) {
        if (buf) {
          parts.push({ type: 'text', text: buf })
          buf = ''
        }
        const answers = template
          .slice(i + 1, end)
          .split(/\/|::/)
          .map(a => a.trim())
          .filter(Boolean)
        parts.push({ type: 'blank', answers })
        i = end + 1
        continue
      }
    }
    buf += ch
    i += 1
  }
  if (buf) parts.push({ type: 'text', text: buf })
  return parts
}

function normalizeBlank(value: string): string {
  return value.trim().toLowerCase().replace(/\s+/g, ' ')
}

export function H5PPlayer({ content, onCompleted }: H5PPlayerProps) {
  const set = useMemo(() => normalize(content), [content])
  const total = set.questions.length
  const [index, setIndex] = useState(0)
  const [showResult, setShowResult] = useState(false)
  const [states, setStates] = useState<QState[]>(() => set.questions.map(() => emptyState()))

  useEffect(() => {
    setStates(set.questions.map(() => emptyState()))
    setIndex(0)
    setShowResult(false)
  }, [set])

  const currentQuestion = set.questions[index]
  const state = states[index] ?? emptyState()

  const update = (patch: Partial<QState>) => {
    setStates(prev => {
      const next = prev.length === total ? [...prev] : set.questions.map(() => emptyState())
      next[index] = { ...(next[index] ?? emptyState()), ...patch }
      return next
    })
  }

  const correctCount = states.reduce((n, st) => n + (st.correct ? 1 : 0), 0)
  const percent = total > 0 ? Math.round((correctCount / total) * 100) : 0

  const advance = () => {
    if (index < total - 1) {
      setIndex(index + 1)
      return
    }
    setShowResult(true)
    onCompleted?.(percent)
  }

  const restart = () => {
    setStates(set.questions.map(() => emptyState()))
    setIndex(0)
    setShowResult(false)
  }

  const advanceLabel = index === total - 1 ? '查看结果' : '下一题'

  const progressText = set.progressText
    .replace(/@current/g, String(index + 1))
    .replace(/@total/g, String(total))

  const renderAdvance = () => (
    <Button variant="primary" size="sm" icon={<ChevronRight size={14} />} iconRight onClick={advance}>
      {advanceLabel}
    </Button>
  )

  const renderTrueFalse = (params: Record<string, unknown>) => {
    const tf = params as unknown as H5PTrueFalseParams
    const l10n = tf.l10n ?? {}
    const trueLabel = l10n.true ?? '正确'
    const falseLabel = l10n.false ?? '错误'
    const behaviour = tf.behaviour ?? {}
    const correctAnswer = String(tf.correct).toLowerCase() === 'true'
    const retryEnabled = behaviour.enableRetry !== false
    const solutionEnabled = behaviour.enableSolutionsButton !== false
    const correctIdx = correctAnswer ? 0 : 1
    const selectedIdx = state.phase === 'revealed' ? correctIdx : state.selected[0]

    const choose = (value: boolean) => {
      if (state.phase !== 'idle') return
      update({ selected: [value ? 0 : 1], phase: 'checked', correct: value === correctAnswer })
    }

    const labels = [trueLabel, falseLabel]
    const values = [true, false]

    let feedbackText = ''
    let feedbackOk = false
    if (state.phase === 'checked') {
      feedbackOk = state.correct
      feedbackText = state.correct
        ? behaviour.feedbackOnCorrect ?? '回答正确！'
        : behaviour.feedbackOnWrong ?? '回答错误，再试一次。'
    } else if (state.phase === 'revealed') {
      feedbackOk = false
      feedbackText = `正确答案：${correctAnswer ? trueLabel : falseLabel}`
    }

    const canAdvance =
      state.phase === 'revealed' ||
      state.correct ||
      (state.phase === 'checked' && !retryEnabled)

    return (
      <div className={s.questionCard}>
        <h3 className={s.questionTitle}>{stripTags(String(tf.statement ?? ''))}</h3>
        <div className={s.questionBody}>
          <div className={s.tfButtons}>
            {labels.map((label, i) => (
              <button
                key={i}
                type="button"
                className={s.tfBtn}
                data-selected={selectedIdx === i || undefined}
                data-correct={state.phase !== 'idle' && correctIdx === i ? 'true' : undefined}
                data-incorrect={
                  state.phase !== 'idle' && selectedIdx === i && correctIdx !== i ? 'true' : undefined
                }
                aria-pressed={state.phase === 'idle' ? state.selected[0] === i : selectedIdx === i}
                disabled={state.phase !== 'idle'}
                onClick={() => choose(values[i])}
              >
                {label}
              </button>
            ))}
          </div>
          {feedbackText && (
            <p
              className={`${s.feedback} ${feedbackOk ? s.feedbackCorrect : s.feedbackIncorrect}`}
              role="alert"
            >
              {feedbackText}
            </p>
          )}
          {state.phase === 'idle' && solutionEnabled && (
            <div className={s.actions}>
              <Button
                variant="ghost"
                size="sm"
                icon={<Eye size={14} />}
                onClick={() => update({ phase: 'revealed' })}
              >
                查看答案
              </Button>
            </div>
          )}
          {state.phase !== 'idle' && (
            <div className={s.actions}>
              {state.phase === 'checked' && !state.correct && retryEnabled && (
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<RotateCcw size={14} />}
                  onClick={() => update(emptyState())}
                >
                  重试
                </Button>
              )}
              {state.phase === 'checked' && !state.correct && solutionEnabled && (
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Eye size={14} />}
                  onClick={() => update({ phase: 'revealed' })}
                >
                  查看答案
                </Button>
              )}
              {canAdvance && renderAdvance()}
            </div>
          )}
        </div>
      </div>
    )
  }

  const renderMultiChoice = (params: Record<string, unknown>) => {
    const mc = params as unknown as H5PMultiChoiceParams
    const answers = Array.isArray(mc.answers) ? mc.answers : []
    const ui = mc.UI ?? {}
    const l10n = mc.l10n ?? {}
    const behaviour = mc.behaviour ?? {}
    const saveCorrect = answers.map((a, i) => (a.correct ? i : -1)).filter(i => i >= 0)
    const isMulti = saveCorrect.length > 1
    const retryEnabled = behaviour.enableRetry !== false
    const solutionEnabled = behaviour.enableSolutionsButton !== false

    const toggle = (i: number) => {
      if (state.phase !== 'idle') return
      if (isMulti) {
        const selected = state.selected.includes(i)
          ? state.selected.filter(x => x !== i)
          : [...state.selected, i]
        update({ selected })
      } else {
        update({ selected: [i] })
      }
    }

    const check = () => {
      if (state.phase !== 'idle' || state.selected.length === 0) return
      const selectedSet = new Set(state.selected)
      const ok =
        selectedSet.size === saveCorrect.length && saveCorrect.every(i => selectedSet.has(i))
      update({ phase: 'checked', correct: ok })
    }

    const reveal = () => {
      if (state.phase === 'revealed') return
      update({ phase: 'revealed', correct: false })
    }

    const answered = state.phase !== 'idle'
    const canAdvance =
      state.phase === 'revealed' ||
      state.correct ||
      (state.phase === 'checked' && !retryEnabled)

    return (
      <div className={s.questionCard}>
        <h3 className={s.questionTitle}>{stripTags(String(mc.question ?? ''))}</h3>
        <div className={s.questionBody}>
          <div role="group" aria-label={isMulti ? '多选题选项' : '单选题选项'}>
            {answers.map((answer, i) => {
              const selected = state.selected.includes(i)
              const showCorrect = answered && !!answer.correct
              const showIncorrect = answered && selected && !answer.correct
              return (
                <button
                  key={i}
                  type="button"
                  className={s.optionBtn}
                  data-selected={selected || undefined}
                  data-correct={showCorrect ? 'true' : undefined}
                  data-incorrect={showIncorrect ? 'true' : undefined}
                  aria-pressed={state.phase === 'idle' ? selected : undefined}
                  disabled={answered}
                  onClick={() => toggle(i)}
                >
                  <span className={s.optionMarker} aria-hidden>
                    {isMulti
                      ? selected
                        ? '✓'
                        : showCorrect
                          ? '✓'
                          : ''
                      : selected
                        ? '●'
                        : showCorrect
                          ? '●'
                          : '○'}
                  </span>
                  <span className={s.optionText}>{stripTags(String(answer.text ?? ''))}</span>
                </button>
              )
            })}
          </div>
          {answered &&
            state.selected.map(i => {
              const answer = answers[i]
              if (!answer) return null
              const text =
                answer.tipsAndFeedback?.chosenFeedback ??
                (answer.correct ? l10n.correct ?? '正确' : l10n.incorrect ?? '错误')
              return (
                <p
                  key={i}
                  className={`${s.feedback} ${
                    answer.correct ? s.feedbackCorrect : s.feedbackIncorrect
                  }`}
                  role="alert"
                >
                  {text}
                </p>
              )
            })}
          {state.phase === 'revealed' &&
            answers.map((answer, i) => {
              if (state.selected.includes(i) || !answer.correct) return null
              return (
                <p key={`nc-${i}`} className={`${s.feedback} ${s.feedbackCorrect}`}>
                  {answer.tipsAndFeedback?.notChosenFeedback ?? '这是正确答案'}
                </p>
              )
            })}
          {state.phase === 'idle' && (
            <div className={s.actions}>
              <Button
                variant="primary"
                size="sm"
                icon={<Check size={14} />}
                disabled={state.selected.length === 0}
                onClick={check}
              >
                {ui.checkAnswerButton ?? '检查'}
              </Button>
              {solutionEnabled && (
                <Button variant="ghost" size="sm" icon={<Eye size={14} />} onClick={reveal}>
                  {ui.showSolutionButton ?? '查看答案'}
                </Button>
              )}
            </div>
          )}
          {answered && (
            <div className={s.actions}>
              {state.phase === 'checked' && !state.correct && retryEnabled && (
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<RotateCcw size={14} />}
                  onClick={() => update(emptyState())}
                >
                  {ui.tryAgainButton ?? '重试'}
                </Button>
              )}
              {state.phase === 'checked' && !state.correct && solutionEnabled && (
                <Button variant="ghost" size="sm" icon={<Eye size={14} />} onClick={reveal}>
                  {ui.showSolutionButton ?? '查看答案'}
                </Button>
              )}
              {canAdvance && renderAdvance()}
            </div>
          )}
        </div>
      </div>
    )
  }

  const renderBlanks = (params: Record<string, unknown>) => {
    const bl = params as unknown as H5PBlanksParams
    const l10n = bl.l10n ?? {}
    const behaviour = bl.behaviour ?? {}
    const retryEnabled = behaviour.enableRetry !== false
    const solutionEnabled = behaviour.enableSolutionsButton !== false
    const parts = parseBlanks(stripTags(String(bl.text ?? '')))
    const blanks = parts.filter((p): p is { type: 'blank'; answers: string[] } => p.type === 'blank')
    const values = blanks.map((_, i) => state.values[i] ?? '')

    const setValue = (i: number, value: string) => {
      if (state.phase !== 'idle') return
      const next = blanks.map((_, idx) => (idx === i ? value : values[idx] ?? ''))
      update({ values: next })
    }

    const check = () => {
      if (state.phase !== 'idle') return
      const results = blanks.map((b, i) => {
        const user = normalizeBlank(values[i] ?? '')
        return user.length > 0 && b.answers.some(a => normalizeBlank(a) === user)
      })
      update({
        phase: 'checked',
        correct: results.length > 0 && results.every(Boolean),
        blankResults: results,
      })
    }

    const reveal = () => {
      if (state.phase === 'revealed') return
      const filled = blanks.map(b => b.answers[0] ?? '')
      update({
        phase: 'revealed',
        values: filled,
        correct: false,
        blankResults: blanks.map(() => true),
      })
    }

    const answered = state.phase !== 'idle'
    const canAdvance =
      state.phase === 'revealed' ||
      state.correct ||
      (state.phase === 'checked' && !retryEnabled)

    let feedbackText = ''
    let feedbackOk = false
    if (state.phase === 'checked') {
      feedbackOk = state.correct
      feedbackText = state.correct
        ? '全部正确！'
        : l10n.incorrectText ?? '有错误，请检查。'
    } else if (state.phase === 'revealed') {
      feedbackText = '已显示答案。'
    }

    let blankCursor = -1

    return (
      <div className={s.questionCard}>
        <div className={s.questionBody}>
          <p className={s.blanksText}>
            {parts.map((part, partIndex) => {
              if (part.type === 'text') {
                return <span key={partIndex}>{part.text}</span>
              }
              blankCursor += 1
              const blankIndex = blankCursor
              const blankOk = state.blankResults[blankIndex]
              return (
                <input
                  key={partIndex}
                  type="text"
                  className={s.blankInput}
                  value={values[blankIndex] ?? ''}
                  readOnly={answered}
                  data-correct={answered && blankOk ? 'true' : undefined}
                  data-incorrect={answered && !blankOk ? 'true' : undefined}
                  onChange={e => setValue(blankIndex, e.target.value)}
                  placeholder="填空"
                  aria-label={`第 ${blankIndex + 1} 个空`}
                  autoComplete="off"
                  spellCheck={false}
                  inputMode="text"
                />
              )
            })}
          </p>
          {feedbackText && (
            <p
              className={`${s.feedback} ${feedbackOk ? s.feedbackCorrect : s.feedbackIncorrect}`}
              role="alert"
            >
              {feedbackText}
            </p>
          )}
          {state.phase === 'idle' && (
            <div className={s.actions}>
              <Button variant="primary" size="sm" icon={<Check size={14} />} onClick={check}>
                {l10n.checkAnswer ?? '检查'}
              </Button>
              {solutionEnabled && (
                <Button variant="ghost" size="sm" icon={<Eye size={14} />} onClick={reveal}>
                  {l10n.showSolution ?? '查看答案'}
                </Button>
              )}
            </div>
          )}
          {answered && (
            <div className={s.actions}>
              {!state.correct && retryEnabled && (
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<RotateCcw size={14} />}
                  onClick={() => update(emptyState())}
                >
                  {l10n.tryAgain ?? '重试'}
                </Button>
              )}
              {state.phase === 'checked' && !state.correct && solutionEnabled && (
                <Button variant="ghost" size="sm" icon={<Eye size={14} />} onClick={reveal}>
                  {l10n.showSolution ?? '查看答案'}
                </Button>
              )}
              {canAdvance && renderAdvance()}
            </div>
          )}
        </div>
      </div>
    )
  }

  const renderQuestion = () => {
    if (!currentQuestion) return null
    const library = (currentQuestion.library || inferLibrary(currentQuestion.params)).split(' ')[0]
    if (library === 'H5P.TrueFalse') return renderTrueFalse(currentQuestion.params)
    if (library === 'H5P.MultiChoice') return renderMultiChoice(currentQuestion.params)
    if (library === 'H5P.Blanks') return renderBlanks(currentQuestion.params)
    return (
      <div className={s.unsupported} role="status">
        暂不支持该互动题型（{library || '未知'}）
      </div>
    )
  }

  const renderResult = () => {
    const passed = percent >= set.passPercent
    const feedback = set.overallFeedback.find(f => percent >= f.from && percent <= f.to)?.feedback
    return (
      <div className={s.resultCard} role="status" aria-live="polite">
        <div className={s.resultScore}>{percent}%</div>
        <p className={s.resultDetail}>
          答对 {correctCount} / {total} 题
        </p>
        {feedback && <div className={s.resultFeedback}>{feedback}</div>}
        <div className={`${s.resultPass} ${passed ? s.passed : s.failed}`}>
          {passed ? '通过' : '未通过'}（及格线 {set.passPercent}%）
        </div>
        <div className={s.resultActions}>
          <Button variant="primary" size="sm" icon={<RotateCcw size={14} />} onClick={restart}>
            重做全部
          </Button>
        </div>
      </div>
    )
  }

  if (total === 0) {
    return (
      <div className={s.root}>
        <div className={s.unsupported}>暂无可用的互动题目</div>
      </div>
    )
  }

  return (
    <div className={s.root}>
      {set.isSet && index === 0 && !showResult && set.intro && (
        <div className={s.intro}>{set.intro}</div>
      )}
      {set.isSet && !showResult && (
        <div className={s.progressWrap}>
          <div className={s.progressText}>{progressText}</div>
          <ProgressBar value={(index + 1) / total} color="var(--mx-m4)" />
        </div>
      )}
      {showResult ? renderResult() : renderQuestion()}
    </div>
  )
}
