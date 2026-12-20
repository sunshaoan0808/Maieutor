import { Fragment, useEffect, useRef, useState } from 'react'
import { Sparkles } from 'lucide-react'
import { Button, Dialog, Input, Notice } from '../../ui'
import { getLocale } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import { useCompanion } from '../companion/companionStore'
import { ApiRequestError, getApiErrorMessage } from '../../services/apiClient'
import {
  answerInteractiveChallenge,
  answerInteractiveDraw,
  getInteractiveChallenge,
  getInteractiveDraw,
  saveInteractiveChallengeWrong,
  saveInteractiveChallengeReflection,
  saveInteractiveDrawWrong,
  saveInteractiveDrawReflection,
  startInteractiveChallenge,
  startInteractiveDraw,
  type AnswerConfidence,
  type ChallengeAttempt,
  type ChallengeQuestion,
  type ChallengeQuestionType,
  type ChallengeResult,
  type DrawMode,
} from '../../services/interactiveChallengeApi'
import { createMemory } from '../../services/memoryApi'
import s from './InteractiveChallenge.module.css'

export interface InteractiveChallengeDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  chapterId: number
  chapterTitle?: string | null
  studySessionId?: number | null
  mode?: 'challenge' | DrawMode
}

interface StoredChallenge {
  attemptId: string
  challengeId?: number
}

interface Draft {
  choice: number | null
  text: string
  order: number[]
  leftPick: number | null
  pairs: Record<number, number>
  spot: number | null
}

const emptyDraft = (): Draft => ({
  choice: null,
  text: '',
  order: [],
  leftPick: null,
  pairs: {},
  spot: null,
})

const storage = {
  read(key: string): StoredChallenge | null {
    try {
      const value = JSON.parse(localStorage.getItem(key) || 'null') as unknown
      if (!value || typeof value !== 'object') return null
      const record = value as Record<string, unknown>
      if (typeof record.attemptId !== 'string') return null
      return {
        attemptId: record.attemptId,
        challengeId: typeof record.challengeId === 'number' ? record.challengeId : undefined,
      }
    } catch {
      return null
    }
  },
  write(key: string, value: StoredChallenge) {
    try {
      localStorage.setItem(key, JSON.stringify(value))
    } catch {
      /* server persistence remains authoritative */
    }
  },
  clear(key: string) {
    try {
      localStorage.removeItem(key)
    } catch {
      /* storage may be unavailable */
    }
  },
}

const TYPE_LABELS: Record<ChallengeQuestionType, { zh: string; en: string }> = {
  card: { zh: '知识卡', en: 'Knowledge card' },
  single_choice: { zh: '选择', en: 'Choice' },
  fill_blank: { zh: '填空', en: 'Fill in' },
  ordering: { zh: '排序', en: 'Order' },
  matching: { zh: '配对', en: 'Match' },
  spot_error: { zh: '挑错', en: 'Spot the error' },
}

function parseJson(raw: string): unknown {
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

function formatAnswer(question: ChallengeQuestion, raw: string, en: boolean): string {
  const value = raw.trim()
  if (!value) return ''
  const { payload } = question
  switch (question.type) {
    case 'card':
      if (value === 'known') return en ? 'Remembered' : '记住了'
      if (value === 'again') return en ? 'Still fuzzy' : '还没记住'
      return value
    case 'single_choice': {
      const index = Number(value)
      const options = payload.options ?? []
      if (Number.isInteger(index) && index >= 0 && index < options.length) {
        return `${String.fromCharCode(65 + index)}. ${options[index]}`
      }
      return value
    }
    case 'fill_blank':
      return value
    case 'ordering': {
      const parsed = parseJson(value)
      const items = payload.items ?? []
      if (Array.isArray(parsed)) {
        const ordered = parsed
          .map(item => typeof item === 'number' && items[item] ? items[item] : null)
          .filter((item): item is string => item !== null)
        if (ordered.length) return ordered.join(' → ')
      }
      return value
    }
    case 'matching': {
      const left = payload.left ?? []
      const right = payload.right ?? []
      const parsed = parseJson(value)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        const record = parsed as Record<string, unknown>
        const pairs = left
          .map((item, index) => {
            const selected = Number(record[String(index)])
            return Number.isInteger(selected) && right[selected]
              ? `${item} → ${right[selected]}`
              : null
          })
          .filter((item): item is string => item !== null)
        if (pairs.length) return pairs.join(en ? '; ' : '；')
      }
      return value
    }
    case 'spot_error': {
      const index = Number(value)
      const sentences = payload.sentences ?? []
      if (Number.isInteger(index) && index >= 0 && index < sentences.length) {
        return en ? `Sentence ${index + 1}: ${sentences[index]}` : `第 ${index + 1} 句：${sentences[index]}`
      }
      return value
    }
  }
}

function formatDraft(question: ChallengeQuestion, draft: Draft, en: boolean): string {
  const { payload } = question
  switch (question.type) {
    case 'card':
      return ''
    case 'single_choice': {
      if (draft.choice === null) return ''
      const option = payload.options?.[draft.choice]
      return option ? `${String.fromCharCode(65 + draft.choice)}. ${option}` : ''
    }
    case 'fill_blank':
      return draft.text.trim()
    case 'ordering': {
      if (draft.order.length === 0) return ''
      const items = draft.order
        .map(index => payload.items?.[index])
        .filter((item): item is string => !!item)
      return items.join(' → ')
    }
    case 'matching': {
      const left = payload.left ?? []
      const right = payload.right ?? []
      const pairs = left
        .map((item, index) => {
          const selected = draft.pairs[index]
          return selected !== undefined && right[selected] ? `${item} → ${right[selected]}` : null
        })
        .filter((item): item is string => item !== null)
      return pairs.join(en ? '; ' : '；')
    }
    case 'spot_error': {
      if (draft.spot === null) return ''
      const sentence = payload.sentences?.[draft.spot]
      return sentence ? (en ? `Sentence ${draft.spot + 1}: ${sentence}` : `第 ${draft.spot + 1} 句：${sentence}`) : ''
    }
  }
}

function buildQuestionDiscussion(
  question: ChallengeQuestion,
  index: number,
  total: number,
  chapterTitle: string | null | undefined,
  result: ChallengeResult | null,
  draft: Draft,
  en: boolean,
): { label: string; starter: string } {
  const typeLabel = TYPE_LABELS[question.type][en ? 'en' : 'zh']
  const isCard = question.type === 'card'
  const label = isCard
    ? (en ? `Draw card ${index + 1}/${total} · ${typeLabel}` : `抽卡第 ${index + 1}/${total} 张 · ${typeLabel}`)
    : (en ? `Challenge Q${index + 1} · ${typeLabel}` : `挑战第 ${index + 1} 题 · ${typeLabel}`)
  const { payload } = question
  const lines: string[] = []
  if (chapterTitle) lines.push(en ? `Chapter: ${chapterTitle}` : `章节：${chapterTitle}`)
  lines.push(isCard
    ? (en ? `Card ${index + 1} of ${total} (${typeLabel}).` : `第 ${index + 1}/${total} 张（${typeLabel}）。`)
    : (en ? `Question ${index + 1} of ${total} (${typeLabel}).` : `第 ${index + 1}/${total} 题（${typeLabel}）。`))
  lines.push(isCard
    ? (en ? `Card front: ${question.prompt}` : `卡片正面：${question.prompt}`)
    : (en ? `Question: ${question.prompt}` : `题目：${question.prompt}`))
  switch (question.type) {
    case 'card':
      break
    case 'single_choice': {
      const options = payload.options ?? []
      options.forEach((option, optionIndex) => {
        lines.push(`${String.fromCharCode(65 + optionIndex)}. ${option}`)
      })
      break
    }
    case 'fill_blank':
      if (payload.sentence) lines.push(en ? `Sentence: ${payload.sentence}` : `原句：${payload.sentence}`)
      break
    case 'ordering':
      if (payload.items?.length) {
        lines.push(en ? 'Items to order:' : '待排序项目：')
        payload.items.forEach((item, itemIndex) => lines.push(`${itemIndex + 1}. ${item}`))
      }
      break
    case 'matching':
      if (payload.left?.length) lines.push(`${en ? 'Left: ' : '左侧：'}${payload.left.join(' / ')}`)
      if (payload.right?.length) lines.push(`${en ? 'Right: ' : '右侧：'}${payload.right.join(' / ')}`)
      break
    case 'spot_error':
      if (payload.sentences?.length) {
        lines.push(en ? 'Sentences:' : '句子：')
        payload.sentences.forEach((sentence, sentenceIndex) => lines.push(`${sentenceIndex + 1}. ${sentence}`))
      }
      break
  }
  if (isCard && !result?.completed) {
    const starter = en
      ? 'Do not reveal the back of this card yet. Ask me one recall question at a time and guide me toward the key point.'
      : '先别直接告诉我卡片背面的答案。请一次问我一个回忆问题，引导我想起这张卡的核心知识点。'
    lines.push(starter)
    return { label, starter: lines.join('\n') }
  }
  if (result?.completed) {
    const answer = result.user_answer && !isCard ? formatAnswer(question, result.user_answer, en) : ''
    if (answer) lines.push(en ? `My answer: ${answer}` : `我的作答：${answer}`)
    if (result.reference_answer) lines.push(en ? `Reference answer: ${result.reference_answer}` : `参考答案：${result.reference_answer}`)
    if (result.explanation) lines.push(en ? `Explanation: ${result.explanation}` : `解析：${result.explanation}`)
    if (result.source_quote) lines.push(en ? `Evidence: ${result.source_quote}` : `依据：${result.source_quote}`)
    const starter = result.correct === true
      ? (en
        ? 'Please use questions to help me think deeper about why this is the key idea and how to recognize it next time. Do not give me the full answer immediately.'
        : '请用提问带我再想深一层：这题的关键逻辑是什么，下次怎么识别？先别直接给我完整答案。')
      : (en
        ? 'Please help me understand this question with guiding questions, using the explanation and the source quote. Do not give me the full answer immediately.'
        : '我还是不太明白这道题，请结合解析和原文用提问帮我一步步弄懂；先别直接给我完整答案。')
    lines.push(starter)
    return { label, starter: lines.join('\n') }
  }
  const draftText = formatDraft(question, draft, en)
  if (draftText) lines.push(en ? `My current thinking: ${draftText}` : `我目前的想法：${draftText}`)
  const starter = en
    ? 'Please do not give me the answer yet. Coach me with one key question at a time so I can reason it out from the clues in the question.'
    : '先别直接告诉我答案。请像教练一样，一次问我一个关键问题，带我从题目线索出发自己想明白。'
  lines.push(starter)
  return { label, starter: lines.join('\n') }
}

export function InteractiveChallengeDialog({
  open,
  onOpenChange,
  chapterId,
  chapterTitle,
  studySessionId,
  mode = 'challenge',
}: InteractiveChallengeDialogProps) {
  const en = getLocale() === 'en-US'
  const uid = useAuthStore(state => state.user?.id)
  const askAbout = useCompanion(state => state.askAbout)
  const isDraw = mode !== 'challenge'
  const drawMode: DrawMode = mode === 'challenge' ? 'mixed' : mode
  const storageKey = `mnemox.interactive-challenge:user:${uid ?? 'guest'}:chapter:${chapterId}${isDraw ? `:draw:${drawMode}` : ''}`
  const [attempt, setAttempt] = useState<ChallengeAttempt | null>(null)
  const [currentIndex, setCurrentIndex] = useState(0)
  const [feedback, setFeedback] = useState<ChallengeResult | null>(null)
  const [cardRevealed, setCardRevealed] = useState<number | null>(null)
  const [draft, setDraft] = useState<Draft>(emptyDraft)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [showSummary, setShowSummary] = useState(false)
  const [savedWrong, setSavedWrong] = useState<Set<number>>(new Set())
  const [remembered, setRemembered] = useState<Set<number>>(new Set())
  const [pendingAction, setPendingAction] = useState<'wrong' | 'memory' | 'reflection' | null>(null)
  const [actionMessage, setActionMessage] = useState('')
  const [confidence, setConfidence] = useState<AnswerConfidence | null>(null)
  const [reflection, setReflection] = useState('')
  const [reflectionSaved, setReflectionSaved] = useState(false)
  const request = useRef(0)
  const submitting = useRef(false)

  const fetchSession = (id: number) =>
    isDraw ? getInteractiveDraw(id) : getInteractiveChallenge(id)
  const startSession = (attemptId: string, sessionId?: number | null) =>
    isDraw
      ? startInteractiveDraw(chapterId, attemptId, drawMode, sessionId ?? null)
      : startInteractiveChallenge(chapterId, attemptId, sessionId ?? null)
  const submitAnswer = (index: number, answer: string, unknown = false) =>
    isDraw
      ? answerInteractiveDraw(
        attempt!.id,
        unknown
          ? { index, unknown: true, ...(confidence ? { confidence } : {}) }
          : { index, answer, ...(confidence ? { confidence } : {}) },
      )
      : unknown
        ? answerInteractiveChallenge(attempt!.id, index, answer, true, confidence)
        : answerInteractiveChallenge(attempt!.id, index, answer, false, confidence)
  const saveWrongSession = (id: number, index: number) =>
    isDraw ? saveInteractiveDrawWrong(id, index) : saveInteractiveChallengeWrong(id, index)
  const saveReflectionSession = (id: number, index: number, text: string) =>
    isDraw
      ? saveInteractiveDrawReflection(id, index, text)
      : saveInteractiveChallengeReflection(id, index, text)
  const prepareError = isDraw
    ? (en ? 'Could not prepare the draw. Please try again.' : '抽卡加载失败，请重试。')
    : (en ? 'Could not prepare the challenge. Please try again.' : '挑战加载失败，请重试。')

  const persist = (value: ChallengeAttempt) => {
    storage.write(storageKey, { attemptId: value.attempt_id, challengeId: value.id })
  }

  const seedSavedWrong = (value: ChallengeAttempt) => {
    const ids = new Set<number>()
    for (const result of value.results) {
      if (result.wrong_question_id != null) ids.add(result.index)
    }
    for (const key of Object.keys(value.summary?.wrong_question_ids ?? {})) {
      ids.add(Number(key))
    }
    return ids
  }

  const accept = (value: ChallengeAttempt) => {
    setAttempt(value)
    persist(value)
    setSavedWrong(seedSavedWrong(value))
    setRemembered(new Set())
    setPendingAction(null)
    setActionMessage('')
    setCardRevealed(null)
    if (value.status === 'generating' || value.status === 'generation_failed') {
      setFeedback(null)
      setDraft(emptyDraft())
      setConfidence(null)
      setReflection('')
      setReflectionSaved(false)
      return
    }
    const generationPending = Boolean(value.generation?.pending)
    if (value.status === 'completed' || (!generationPending && value.questions.length > 0 && value.questions.every(q => q.state === 'completed'))) {
      setShowSummary(true)
      setFeedback(null)
      setDraft(emptyDraft())
      setConfidence(null)
      setReflection('')
      setReflectionSaved(false)
      setCurrentIndex(Math.max(0, value.questions.length - 1))
      return
    }
    const firstOpen = value.questions.findIndex(q => q.state !== 'completed')
    const target = firstOpen < 0 ? Math.max(0, value.questions.length - 1) : firstOpen
    const targetFeedback = value.results.find(result => result.index === target && !result.completed) ?? null
    setShowSummary(false)
    setCurrentIndex(target)
    setFeedback(targetFeedback)
    setDraft(emptyDraft())
    setConfidence(targetFeedback?.confidence ?? null)
    setReflection(targetFeedback?.self_explanation ?? '')
    setReflectionSaved(Boolean(targetFeedback?.self_explanation))
  }

  const load = async () => {
    const version = ++request.current
    setBusy(true)
    setError('')
    setAttempt(null)
    setFeedback(null)
    setDraft(emptyDraft())
    setConfidence(null)
    setReflection('')
    setReflectionSaved(false)
    setShowSummary(false)
    setCurrentIndex(0)
    setCardRevealed(null)
    const stored = storage.read(storageKey)
    let attemptId = stored?.attemptId ?? crypto.randomUUID()
    try {
      if (stored?.challengeId != null) {
        try {
          const value = await fetchSession(stored.challengeId)
          if (version !== request.current) return
          if (value.status !== 'completed') {
            accept(value)
            return
          }
          storage.clear(storageKey)
        } catch (err) {
          if (version !== request.current) return
          if (!(err instanceof ApiRequestError && err.status === 404)) throw err
          storage.clear(storageKey)
        }
        attemptId = crypto.randomUUID()
      }
      storage.write(storageKey, { attemptId })
      const value = await startSession(attemptId, studySessionId ?? null)
      if (version === request.current) accept(value)
    } catch (err) {
      if (version === request.current) {
        setError(getApiErrorMessage(
          err,
          prepareError,
        ))
      }
    } finally {
      if (version === request.current) setBusy(false)
    }
  }

  useEffect(() => {
    if (!open) return
    setSavedWrong(new Set())
    setRemembered(new Set())
    setPendingAction(null)
    setActionMessage('')
    setCardRevealed(null)
    void load()
    return () => {
      request.current++
    }
  // A new account or chapter invalidates every response from the previous attempt.
  }, [open, storageKey])

  const generationPending = Boolean(isDraw && attempt?.generation?.pending)
  useEffect(() => {
    if (!open || !attempt || (attempt.status !== 'generating' && !generationPending)) return
    let cancelled = false
    const timer = window.setInterval(() => {
      void fetchSession(attempt.id).then(value => {
        if (cancelled) return
        if (value.status === 'generating') setAttempt(value)
        else if (isDraw) {
          // Progressive draw: adopt newly generated cards without moving the learner.
          setAttempt(value)
        } else accept(value)
      }).catch(() => {
        /* keep polling the durable attempt; manual retry remains available */
      })
    }, 2000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [open, attempt?.id, attempt?.status, generationPending])

  const retryGeneration = async () => {
    if (!attempt || busy) return
    const version = request.current
    setBusy(true)
    setError('')
    try {
      const value = await startSession(
        attempt.attempt_id,
        studySessionId ?? attempt.study_session_id,
      )
      if (version === request.current) accept(value)
    } catch (err) {
      if (version === request.current) {
        setError(getApiErrorMessage(
          err,
          prepareError,
        ))
      }
    } finally {
      if (version === request.current) setBusy(false)
    }
  }

  const restart = async () => {
    const version = ++request.current
    storage.clear(storageKey)
    setBusy(true)
    setError('')
    setAttempt(null)
    setFeedback(null)
    setDraft(emptyDraft())
    setConfidence(null)
    setReflection('')
    setReflectionSaved(false)
    setShowSummary(false)
    setCurrentIndex(0)
    setCardRevealed(null)
    try {
      const value = await startSession(crypto.randomUUID(), studySessionId ?? null)
      if (version === request.current) accept(value)
    } catch (err) {
      if (version === request.current) {
        setError(getApiErrorMessage(
          err,
          prepareError,
        ))
      }
    } finally {
      if (version === request.current) setBusy(false)
    }
  }

  const question = attempt?.questions[currentIndex]
  const total = attempt?.progress?.total ?? attempt?.questions.length ?? 5
  const answered = attempt?.progress?.answered ?? 0
  const items = question?.payload.items ?? []
  const left = question?.payload.left ?? []

  const needsConfidence = question?.type !== 'card' && !feedback?.confidence
  const canSubmit = (() => {
    if (!question) return false
    switch (question.type) {
      case 'card':
        return false
      case 'single_choice':
        return draft.choice !== null
      case 'fill_blank':
        return draft.text.trim().length > 0
      case 'ordering':
        return items.length > 0 && draft.order.length === items.length
      case 'matching':
        return left.length > 0 && left.every((_, index) => draft.pairs[index] !== undefined)
      case 'spot_error':
        return draft.spot !== null
    }
  })()

  const buildAnswer = (current: ChallengeQuestion): string => {
    switch (current.type) {
      case 'card':
        return ''
      case 'single_choice':
        return String(draft.choice ?? 0)
      case 'fill_blank':
        return draft.text
      case 'ordering':
        return JSON.stringify(draft.order)
      case 'matching': {
        const pairs: Record<string, number> = {}
        ;(current.payload.left ?? []).forEach((_, index) => {
          pairs[String(index)] = draft.pairs[index] ?? -1
        })
        return JSON.stringify(pairs)
      }
      case 'spot_error':
        return String(draft.spot ?? 0)
    }
  }

  const submit = async () => {
    if (!attempt || !question || submitting.current || !canSubmit || (needsConfidence && !confidence)) return
    const version = request.current
    submitting.current = true
    setBusy(true)
    setError('')
    setActionMessage('')
    try {
      const response = await submitAnswer(currentIndex, buildAnswer(question))
      if (version !== request.current) return
      setAttempt(response.attempt)
      persist(response.attempt)
      setFeedback(response.feedback)
      if (response.feedback.wrong_question_id != null) {
        setSavedWrong(current => new Set(current).add(currentIndex))
      }
      if (!response.feedback.completed) setDraft(emptyDraft())
      setConfidence(response.feedback.confidence ?? confidence)
      setReflection(response.feedback.self_explanation ?? '')
      setReflectionSaved(Boolean(response.feedback.self_explanation))
    } catch (err) {
      if (version === request.current) {
        setError(getApiErrorMessage(
          err,
          en ? 'Could not submit your answer. Your answer is kept; please try again.' : '提交失败，答案已保留，请重试。',
        ))
      }
    } finally {
      submitting.current = false
      if (version === request.current) setBusy(false)
    }
  }

  const rateCard = async (known: boolean) => {
    if (!attempt || !question || question.type !== 'card' || submitting.current || busy || feedback?.completed) return
    const version = request.current
    submitting.current = true
    setBusy(true)
    setError('')
    setActionMessage('')
    try {
      const response = await answerInteractiveDraw(attempt.id, { index: currentIndex, known })
      if (version !== request.current) return
      setAttempt(response.attempt)
      persist(response.attempt)
      setFeedback(response.feedback)
    } catch (err) {
      if (version === request.current) {
        setError(getApiErrorMessage(
          err,
          en ? 'Could not rate this card. Please try again.' : '卡片标记失败，请重试。',
        ))
      }
    } finally {
      submitting.current = false
      if (version === request.current) setBusy(false)
    }
  }

  const next = () => {
    if (!attempt) return
    setActionMessage('')
    setCardRevealed(null)
    const allCompleted = attempt.questions.length > 0 && attempt.questions.every(q => q.state === 'completed')
    if (allCompleted) {
      if (attempt.generation?.pending) {
        setActionMessage(en ? 'Next card is still being generated in the background…' : '下一张卡正在后台生成，稍等就好…')
        return
      }
      setShowSummary(true)
      setFeedback(null)
      setDraft(emptyDraft())
      return
    }
    const after = attempt.questions.findIndex((q, index) => index > currentIndex && q.state !== 'completed')
    const any = attempt.questions.findIndex(q => q.state !== 'completed')
    const target = after >= 0 ? after : any
    if (target >= 0) setCurrentIndex(target)
    setFeedback(target >= 0
      ? attempt.results.find(result => result.index === target && !result.completed) ?? null
      : null)
    setDraft(emptyDraft())
    setConfidence(null)
    setReflection('')
    setReflectionSaved(false)
  }

  const answerUnknown = async () => {
    if (!attempt || !question || submitting.current || busy || feedback?.completed) return
    const version = request.current
    submitting.current = true
    setBusy(true)
    setError('')
    setActionMessage('')
    try {
      const response = await submitAnswer(currentIndex, '', true)
      if (version !== request.current) return
      setAttempt(response.attempt)
      persist(response.attempt)
      setFeedback(response.feedback)
      setConfidence(response.feedback.confidence ?? confidence)
      if (response.feedback.wrong_question_id != null) {
        setSavedWrong(current => new Set(current).add(currentIndex))
      }
    } catch (err) {
      if (version === request.current) {
        setError(getApiErrorMessage(
          err,
          en ? 'Could not mark this question. Please try again.' : '标记不会失败，请重试。',
        ))
      }
    } finally {
      submitting.current = false
      if (version === request.current) setBusy(false)
    }
  }

  const saveReflection = async () => {
    if (!attempt || !question || question.type === 'card' || !feedback?.correct || !reflection.trim() || reflectionSaved || pendingAction || busy) return
    const version = request.current
    const text = reflection.trim()
    setPendingAction('reflection')
    setActionMessage('')
    try {
      await saveReflectionSession(attempt.id, currentIndex, text)
      if (version !== request.current) return
      setReflectionSaved(true)
      setFeedback(current => current ? { ...current, self_explanation: text } : current)
    } catch (err) {
      if (version === request.current) {
        setActionMessage(getApiErrorMessage(
          err,
          en ? 'Could not save your reasoning. Please retry.' : '记下理由失败，请重试。',
        ))
      }
    } finally {
      if (version === request.current) setPendingAction(null)
    }
  }

  const saveWrong = async () => {
    if (!attempt || !question || question.type === 'card' || savedWrong.has(currentIndex) || pendingAction || busy) return
    const version = request.current
    setPendingAction('wrong')
    setActionMessage('')
    try {
      await saveWrongSession(attempt.id, currentIndex)
      if (version !== request.current) return
      setSavedWrong(current => new Set(current).add(currentIndex))
    } catch (err) {
      if (version === request.current) {
        setActionMessage(getApiErrorMessage(
          err,
          en ? 'Could not save to wrong-question book. Please retry.' : '存为错题失败，请重试。',
        ))
      }
    } finally {
      if (version === request.current) setPendingAction(null)
    }
  }

  const rememberKnowledge = async () => {
    if (!attempt || !question || !feedback?.completed || remembered.has(currentIndex) || pendingAction) return
    if (!feedback.reference_answer && !feedback.explanation) {
      setActionMessage(en ? 'No key knowledge to save yet.' : '暂无可保存的核心知识点。')
      return
    }
    const version = request.current
    setPendingAction('memory')
    setActionMessage('')
    try {
      const chapter = chapterTitle || attempt.chapter_title || ''
      const lines = [question.type === 'card' ? `卡片：${question.prompt}` : `题目：${question.prompt}`]
      if (feedback.reference_answer) lines.push(`答案：${feedback.reference_answer}`)
      if (feedback.explanation) lines.push(`解析：${feedback.explanation}`)
      if (feedback.source_quote) lines.push(`依据：${feedback.source_quote}`)
      const saved = await createMemory({
        memory_key: `${question.type === 'card' ? '抽卡核心知识' : '挑战核心知识'}｜${chapter}｜${question.prompt}`.slice(0, 100),
        memory_value: lines.join('\n').slice(0, 2000),
        category: 'practice',
        confidence: 0.85,
      })
      if (version !== request.current) return
      if (saved) {
        setRemembered(current => new Set(current).add(currentIndex))
        // Success is shown inline on the button; clear stale error text.
      } else {
        setActionMessage(en ? 'Could not save to long-term memory. Please retry.' : '存入长期记忆失败，请重试。')
      }
    } finally {
      if (version === request.current) setPendingAction(null)
    }
  }

  const toggleOrder = (displayIndex: number) => {
    setDraft(current => {
      if (current.order.includes(displayIndex)) {
        return { ...current, order: current.order.filter(index => index !== displayIndex) }
      }
      return { ...current, order: [...current.order, displayIndex] }
    })
  }

  const pickLeft = (index: number) => {
    setDraft(current => {
      const pairs = { ...current.pairs }
      if (pairs[index] !== undefined) delete pairs[index]
      return { ...current, pairs, leftPick: index }
    })
  }

  const pickRight = (index: number) => {
    setDraft(current => {
      const pairs = { ...current.pairs }
      for (const key of Object.keys(pairs)) {
        if (pairs[Number(key)] === index) delete pairs[Number(key)]
      }
      if (current.leftPick === null) return { ...current, pairs }
      pairs[current.leftPick] = index
      return { ...current, pairs, leftPick: null }
    })
  }

  const renderSentence = (sentence: string) => {
    const parts = sentence.split('____')
    return parts.map((part, index) => (
      <Fragment key={index}>
        {part}
        {index < parts.length - 1 && <span className={s.blank}>____</span>}
      </Fragment>
    ))
  }

  const renderQuestionInput = (current: ChallengeQuestion) => {
    switch (current.type) {
      case 'card':
        return null
      case 'single_choice': {
        const options = current.payload.options ?? []
        return (
          <div className={s.options} role="group" aria-label={en ? 'Answer options' : '答案选项'}>
            {options.map((option, index) => (
              <button
                key={index}
                type="button"
                className={s.option}
                data-selected={draft.choice === index || undefined}
                aria-pressed={draft.choice === index}
                disabled={busy}
                onClick={() => setDraft(value => ({ ...value, choice: index }))}
              >
                <span className={s.optionKey}>{String.fromCharCode(65 + index)}</span>
                <span>{option}</span>
              </button>
            ))}
          </div>
        )
      }
      case 'fill_blank':
        return (
          <div className={s.fillBlank}>
            <p className={s.sentence}>{renderSentence(current.payload.sentence ?? '')}</p>
            <Input
              value={draft.text}
              disabled={busy}
              placeholder={en ? 'Type your answer' : '输入答案'}
              aria-label={en ? 'Fill in the blank' : '填空答案'}
              onChange={event => setDraft(value => ({ ...value, text: event.target.value }))}
              onKeyDown={event => {
                if (event.key !== 'Enter' || event.nativeEvent.isComposing || event.keyCode === 229) return
                event.preventDefault()
                if (!busy && pendingAction === null && canSubmit && (!needsConfidence || confidence)) {
                  void submit()
                }
              }}
            />
          </div>
        )
      case 'ordering':
        return (
          <div className={s.orderList} role="group" aria-label={en ? 'Ordering items' : '排序选项'}>
            {items.map((item, index) => {
              const position = draft.order.indexOf(index)
              const selected = position >= 0
              return (
                <button
                  key={index}
                  type="button"
                  className={s.orderItem}
                  data-selected={selected || undefined}
                  aria-pressed={selected}
                  disabled={busy}
                  onClick={() => toggleOrder(index)}
                >
                  {selected && <span className={s.orderBadge}>{position + 1}</span>}
                  <span>{item}</span>
                </button>
              )
            })}
          </div>
        )
      case 'matching': {
        const right = current.payload.right ?? []
        const leftForRight = (rightIndex: number) =>
          Object.keys(draft.pairs).map(Number).find(leftIndex => draft.pairs[leftIndex] === rightIndex)
        return (
          <div className={s.matchGrid}>
            <div className={s.matchCol} role="group" aria-label={en ? 'Left column' : '左栏'}>
              {left.map((item, index) => {
                const paired = draft.pairs[index] !== undefined
                const picked = draft.leftPick === index
                return (
                  <button
                    key={index}
                    type="button"
                    className={s.matchItem}
                    data-selected={picked || undefined}
                    data-paired={paired || undefined}
                    aria-pressed={picked || paired}
                    disabled={busy}
                    onClick={() => pickLeft(index)}
                  >
                    {paired && <span className={s.pairBadge}>{index + 1}</span>}
                    <span>{item}</span>
                  </button>
                )
              })}
            </div>
            <div className={s.matchCol} role="group" aria-label={en ? 'Right column' : '右栏'}>
              {right.map((item, index) => {
                const pairedLeft = leftForRight(index)
                return (
                  <button
                    key={index}
                    type="button"
                    className={s.matchItem}
                    data-paired={pairedLeft !== undefined || undefined}
                    aria-pressed={pairedLeft !== undefined}
                    disabled={busy}
                    onClick={() => pickRight(index)}
                  >
                    {pairedLeft !== undefined && <span className={s.pairBadge}>{pairedLeft + 1}</span>}
                    <span>{item}</span>
                  </button>
                )
              })}
            </div>
          </div>
        )
      }
      case 'spot_error': {
        const sentences = current.payload.sentences ?? []
        return (
          <div className={s.sentences} role="group" aria-label={en ? 'Sentences' : '句子'}>
            {sentences.map((sentence, index) => (
              <button
                key={index}
                type="button"
                className={s.sentenceBtn}
                data-selected={draft.spot === index || undefined}
                aria-pressed={draft.spot === index}
                disabled={busy}
                onClick={() => setDraft(value => ({ ...value, spot: index }))}
              >
                <span className={s.sentenceNum}>{index + 1}</span>
                <span>{sentence}</span>
              </button>
            ))}
          </div>
        )
      }
    }
  }

  const renderFeedback = (result: ChallengeResult) => {
    const correct = result.correct === true
    const wrongSaved = savedWrong.has(currentIndex)
    const memorySaved = remembered.has(currentIndex)
    const isCard = question?.type === 'card'
    const verdict = isCard
      ? (correct
        ? (en ? 'Remembered' : '记住了')
        : (en ? 'One more look' : '再复习一下'))
      : (correct ? (en ? 'Correct' : '回答正确') : (en ? 'Incorrect' : '回答错误'))
    return (
      <div className={s.feedback} data-feedback={correct ? 'correct' : 'incorrect'}>
        <span className={s.verdict} data-correct={correct || undefined} role="status">
          {verdict}
        </span>
        {result.explanation && <p className={s.explanation}>{result.explanation}</p>}
        {result.reference_answer && (
          <p className={s.reference}>
            <strong>{isCard ? (en ? 'Answer' : '答案') : (en ? 'Reference answer' : '参考答案')}：</strong>{result.reference_answer}
          </p>
        )}
        {result.source_quote && <blockquote className={s.quote}>{result.source_quote}</blockquote>}
        {!isCard && result.confidence && (
          <p className={s.confidenceNote}>
            {en ? 'Confidence before answering' : '答前把握度'}：{{
              certain: en ? 'Sure' : '很确定',
              unsure: en ? 'Unsure' : '有点犹豫',
              guess: en ? 'Guess' : '猜的',
            }[result.confidence]}
          </p>
        )}
        {!isCard && correct && (
          <div className={s.reflectionBox}>
            <strong className={s.reflectionTitle}>{en ? 'Think one step further' : '再想一步'}</strong>
            <p className={s.reflectionPrompt}>
              {en
                ? 'If one condition in the question changed, or you used another example, would your conclusion still hold? Explain why in one sentence.'
                : '如果题目条件改一个字，或换一个例子，你的结论还成立吗？用一句话说说为什么。'}
            </p>
            {reflectionSaved ? (
              <p className={s.reflectionSaved}>{en ? '✓ Saved: ' : '✓ 已记下：'}{reflection}</p>
            ) : (
              <>
                <textarea
                  className={s.reflectionInput}
                  value={reflection}
                  maxLength={500}
                  disabled={busy || pendingAction !== null}
                  aria-label={en ? 'Reasoning after a correct answer' : '答对后的理由'}
                  placeholder={en ? 'One sentence is enough' : '一句话即可（可选）'}
                  onChange={event => setReflection(event.target.value)}
                />
                <Button
                  variant="soft"
                  size="sm"
                  loading={pendingAction === 'reflection'}
                  disabled={busy || pendingAction !== null || !reflection.trim()}
                  onClick={() => void saveReflection()}
                >
                  {en ? 'Save reasoning' : '记下理由'}
                </Button>
              </>
            )}
          </div>
        )}
        <div className={s.helperActions}>
          {!isCard && (
            <Button
              variant="soft"
              size="sm"
              className={s.helperBtn}
              loading={pendingAction === 'wrong'}
              disabled={busy || pendingAction !== null || wrongSaved}
              onClick={() => void saveWrong()}
            >
              {wrongSaved ? (en ? '✓ Saved as wrong' : '✓ 已存错题') : (en ? 'Save as wrong' : '存为错题')}
            </Button>
          )}
          <Button
            variant="soft"
            size="sm"
            className={s.helperBtn}
            loading={pendingAction === 'memory'}
            disabled={busy || pendingAction !== null || memorySaved}
            onClick={() => void rememberKnowledge()}
          >
            {memorySaved ? (en ? '✓ In long-term memory' : '✓ 已存长期记忆') : (en ? 'Long-term memory' : '长期记忆')}
          </Button>
        </div>
        <div className={s.actions}>
          <Button variant="primary" block disabled={busy || pendingAction !== null} onClick={next}>
            {isCard ? (en ? 'Next card' : '下一张') : (en ? 'Next' : '下一题')}
          </Button>
        </div>
        {actionMessage && <p className={s.actionMessage} role="status">{actionMessage}</p>}
      </div>
    )
  }

  const renderSummary = (value: ChallengeAttempt) => {
    const summary = value.summary
    if (!summary) return null
    const summaryTotal = summary.total ?? 5
    if (isDraw) {
      const cardsTotal = summary.cards_total ?? 0
      const cardsKnown = summary.cards_known ?? 0
      const questionsTotal = summary.questions_total ?? 0
      const questionsCorrect = summary.questions_correct ?? 0
      const wrongCount = Object.keys(summary.wrong_question_ids ?? {}).length
      const actualMode = summary.draw_mode ?? drawMode
      const cardLine = cardsTotal > 0
        ? (en ? `Cards remembered ${cardsKnown} / ${cardsTotal}` : `知识卡记住 ${cardsKnown} / ${cardsTotal}`)
        : ''
      const questionLine = questionsTotal > 0
        ? (en ? `Questions correct ${questionsCorrect} / ${questionsTotal}` : `问题答对 ${questionsCorrect} / ${questionsTotal}`)
        : ''
      const breakdown = actualMode === 'cards'
        ? cardLine
        : actualMode === 'questions'
          ? questionLine
          : [cardLine, questionLine].filter(Boolean).join(' · ')
      return (
        <div className={s.summary} data-feedback="summary">
          <h3>{en ? 'Draw complete' : '抽卡完成'}</h3>
          <p className={s.score}>{summary.correct_count}<span> / {summaryTotal}</span></p>
          {breakdown && <p className={s.correctLine}>{breakdown}</p>}
          {wrongCount > 0 && (
            <p className={s.wrong}>{en ? `Wrong questions: ${wrongCount}` : `错题 ${wrongCount} 道`}</p>
          )}
          {(summary.high_confidence_wrong ?? 0) > 0 && (
            <p className={s.wrong}>
              {en
                ? `${summary.high_confidence_wrong} were “sure but wrong” — moved to the front of review`
                : `其中 ${summary.high_confidence_wrong} 道“很确定但答错”，已提前安排复习`}
            </p>
          )}
          <div className={s.summaryActions}>
            <Button variant="primary" block loading={busy} disabled={busy} onClick={() => void restart()}>
              {en ? 'Draw 5 again' : '再抽 5 张'}
            </Button>
            <Button variant="secondary" block disabled={busy} onClick={() => onOpenChange(false)}>
              {en ? 'Done' : '完成'}
            </Button>
          </div>
        </div>
      )
    }
    const wrongCount = Object.keys(summary.wrong_question_ids ?? {}).length
    const hasMastery = typeof summary.mastery_before === 'number' && typeof summary.mastery_after === 'number'
    return (
      <div className={s.summary} data-feedback="summary">
        <h3>{en ? 'Challenge complete' : '挑战完成'}</h3>
        <p className={s.score}>{summary.score}<span> / 100</span></p>
        <p className={s.correctLine}>{en ? `Correct ${summary.correct_count} / ${summaryTotal}` : `答对 ${summary.correct_count} / ${summaryTotal}`}</p>
        {hasMastery && (
          <p className={s.mastery}>
            {en ? 'Mastery' : '掌握度'} {summary.mastery_before}% → {summary.mastery_after}%
          </p>
        )}
        <p className={s.wrong}>{en ? `Wrong questions: ${wrongCount}` : `错题 ${wrongCount} 道`}</p>
        {(summary.high_confidence_wrong ?? 0) > 0 && (
          <p className={s.wrong}>
            {en
              ? `${summary.high_confidence_wrong} were “sure but wrong” — moved to the front of review`
              : `其中 ${summary.high_confidence_wrong} 道“很确定但答错”，已提前安排复习`}
          </p>
        )}
        <div className={s.summaryActions}>
          <Button variant="primary" block loading={busy} disabled={busy} onClick={() => void restart()}>
            {en ? 'Try another round' : '再来一轮'}
          </Button>
          <Button variant="secondary" block disabled={busy} onClick={() => onOpenChange(false)}>
            {en ? 'Done' : '完成'}
          </Button>
        </div>
      </div>
    )
  }

  const title = chapterTitle || attempt?.chapter_title || undefined
  const loading = !attempt && busy || attempt?.status === 'generating'
  const drawBadge = drawMode === 'cards'
    ? (en ? '5 cards' : '5 张知识卡')
    : drawMode === 'questions'
      ? (en ? '5 questions' : '5 道互动题')
      : (en ? 'Cards + questions' : '卡片 + 问题')
  const drawLoading = drawMode === 'cards'
    ? (en ? 'Drawing 5 knowledge cards…' : '正在抽取 5 张知识卡…')
    : drawMode === 'questions'
      ? (en ? 'Preparing 5 interactive questions…' : '正在准备 5 道互动题…')
      : (en ? 'Drawing 5 cards and questions…' : '正在抽取 5 张卡片与问题…')

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      width={34}
      title={isDraw ? (en ? 'Draw Mode' : '抽卡模式') : (en ? '3-Minute Challenge' : '3 分钟挑战')}
      description={title}
    >
      <div className={s.wrap}>
        {error && (
          <Notice tone="danger" title={en ? 'Please retry' : '请重试'}>
            {error}
          </Notice>
        )}

        {loading && (
          <div className={s.loading} role="status">
            <p>{isDraw
              ? drawLoading
              : (en ? 'Preparing 5 interactive questions…' : '正在准备 5 道互动题…')}</p>
          </div>
        )}

        {attempt?.status === 'generation_failed' && (
          <div className={s.errorCard} role="alert">
            <h3>{isDraw
              ? (en ? 'Draw unavailable for now' : '抽卡内容暂时生成失败')
              : (en ? 'Challenge unavailable for now' : '题目暂时生成失败')}</h3>
            <p>{isDraw
              ? (en ? 'No cards, questions or scores were fabricated. You can retry this attempt.' : '本次尚未生成有效卡片、题目或分数，可以重试。')
              : (en ? 'No questions or scores were fabricated. You can retry this attempt.' : '本次尚未生成有效题目或分数，可以重试。')}</p>
            <Button variant="primary" loading={busy} disabled={busy} onClick={() => void retryGeneration()}>
              {en ? 'Try again' : '再试一次'}
            </Button>
          </div>
        )}

        {attempt && (attempt.status === 'ready' || attempt.status === 'completed') && !showSummary && question && (
          <>
            <header className={s.head}>
              <div className={s.metaRow}>
                <span className={s.progress}>
                  {isDraw
                    ? (en ? `Draw ${currentIndex + 1} / ${total}` : `抽卡 ${currentIndex + 1} / ${total}`)
                    : (en ? `Question ${currentIndex + 1} / ${total}` : `第 ${currentIndex + 1} / ${total} 题`)}
                  <span className={s.answered}> · {isDraw
                    ? (en ? `${answered} completed` : `已完成 ${answered}`)
                    : (en ? `${answered} answered` : `已答 ${answered}`)}</span>
                </span>
                <span className={s.badge}>{isDraw ? drawBadge : (en ? 'About 3 min' : '约 3 分钟')}</span>
              </div>
              <div className={s.track} aria-hidden>
                <div className={s.fill} style={{ width: `${total ? (answered / total) * 100 : 0}%` }} />
              </div>
              {isDraw && attempt.generation?.pending && (
                <p className={s.actionMessage} role="status">
                  {en
                    ? `Card ${attempt.generation.generated} of ${attempt.generation.total} ready · more are being generated in the background`
                    : `已备好 ${attempt.generation.generated}/${attempt.generation.total} 张 · 其余正在后台生成，先答这一张`}
                </p>
              )}
              {isDraw && attempt.generation?.failed && !attempt.generation.pending && (
                <p className={s.actionMessage} role="status">
                  {en ? 'Some cards could not be generated; the ready ones still work.' : '部分卡片生成失败，已生成的卡片仍可继续使用。'}
                </p>
              )}
            </header>

            <div className={s.questionCard}>
              <div className={s.qHead}>
                <span className={s.qIndex}>{question.type === 'card'
                  ? (en ? `Card ${currentIndex + 1}` : `第 ${currentIndex + 1} 张`)
                  : (en ? `Question ${currentIndex + 1}` : `第 ${currentIndex + 1} 题`)}</span>
                <span className={s.qType}>{TYPE_LABELS[question.type][en ? 'en' : 'zh']}</span>
              </div>
              <h3 className={s.prompt}>{question.prompt}</h3>
              <Button
                variant="soft"
                size="sm"
                className={s.aiBtn}
                disabled={busy}
                onClick={() => {
                  const discussion = buildQuestionDiscussion(
                    question,
                    currentIndex,
                    total,
                    title,
                    feedback?.completed ? feedback : null,
                    draft,
                    en,
                  )
                  onOpenChange(false)
                  askAbout(discussion.label, chapterId, { starter: discussion.starter })
                }}
              >
                <Sparkles size={14} aria-hidden />
                {en ? 'Discuss with AI' : '和 AI 讨论'}
              </Button>

              {question.type === 'card' && !feedback?.completed ? (
                <div className={s.cardBody}>
                  {cardRevealed === currentIndex ? (
                    <>
                      <div className={s.cardBack}>
                        <span className={s.cardBackLabel}>{en ? 'Answer' : '答案'}</span>
                        <p className={s.cardAnswer}>{question.payload.back ?? ''}</p>
                        {question.payload.explanation && (
                          <p className={s.explanation}>{question.payload.explanation}</p>
                        )}
                        {question.payload.source_quote && (
                          <blockquote className={s.quote}>{question.payload.source_quote}</blockquote>
                        )}
                      </div>
                      <div className={s.cardActions}>
                        <Button variant="ghost" disabled={busy || pendingAction !== null}
                          onClick={() => void rateCard(false)}>
                          {en ? 'Still fuzzy' : '还没记住'}
                        </Button>
                        <Button variant="primary" loading={busy} disabled={busy || pendingAction !== null}
                          onClick={() => void rateCard(true)}>
                          {en ? 'Got it' : '记住了'}
                        </Button>
                      </div>
                    </>
                  ) : (
                    <>
                      <p className={s.cardTip}>
                        {en ? 'Recall the answer first, then flip the card.' : '先自己回忆，再翻面核对。'}
                      </p>
                      <div className={s.actions}>
                        <Button variant="primary" block disabled={busy}
                          onClick={() => setCardRevealed(currentIndex)}>
                          {en ? 'Flip card' : '翻面看答案'}
                        </Button>
                      </div>
                    </>
                  )}
                  {actionMessage && <p className={s.actionMessage} role="status">{actionMessage}</p>}
                </div>
              ) : feedback?.completed ? renderFeedback(feedback) : (
                <>
                  {feedback && !feedback.completed && (
                    <div className={s.retryNotice} role="alert">
                      <span>{en ? 'Not quite. You have one more try.' : '回答不正确，还有 1 次机会。'}</span>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={busy || pendingAction !== null}
                        onClick={() => void answerUnknown()}
                      >
                        {en ? 'Skip and reveal' : '跳过看答案'}
                      </Button>
                    </div>
                  )}
                  {feedback?.hint && (
                    <div className={s.hintBox} role="status">
                      <strong>{en ? 'Hint' : '提示'}</strong>
                      <p>{feedback.hint}</p>
                    </div>
                  )}
                  {renderQuestionInput(question)}
                  {needsConfidence && (
                    <div className={s.confidenceRow} role="group" aria-label={en ? 'Confidence before answering' : '答前把握度'}>
                      <span className={s.confidenceLabel}>{en ? 'How sure are you?' : '答前把握度'}</span>
                      {([
                        { value: 'certain' as const, zh: '很确定', en: 'Sure' },
                        { value: 'unsure' as const, zh: '有点犹豫', en: 'Unsure' },
                        { value: 'guess' as const, zh: '猜的', en: 'Guess' },
                      ]).map(option => (
                        <button
                          key={option.value}
                          type="button"
                          className={s.confidenceBtn}
                          data-selected={confidence === option.value || undefined}
                          aria-pressed={confidence === option.value}
                          disabled={busy}
                          onClick={() => setConfidence(option.value)}
                        >
                          {en ? option.en : option.zh}
                        </button>
                      ))}
                    </div>
                  )}
                  <div className={s.helperActions}>
                    {!feedback && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className={s.helperBtn}
                        disabled={busy || pendingAction !== null}
                        onClick={() => void answerUnknown()}
                      >
                        {en ? "I don't know" : '不会'}
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      className={s.helperBtn}
                      loading={pendingAction === 'wrong'}
                      disabled={busy || pendingAction !== null || savedWrong.has(currentIndex)}
                      onClick={() => void saveWrong()}
                    >
                      {savedWrong.has(currentIndex)
                        ? (en ? 'Saved as wrong' : '已存错题')
                        : (en ? 'Save as wrong' : '存为错题')}
                    </Button>
                  </div>
                  {actionMessage && <p className={s.actionMessage} role="status">{actionMessage}</p>}
                  <div className={s.actions}>
                    {question.type === 'ordering' && (
                      <Button variant="ghost" disabled={busy || pendingAction !== null || draft.order.length === 0}
                        onClick={() => setDraft(value => ({ ...value, order: [] }))}>
                        {en ? 'Reset' : '重置'}
                      </Button>
                    )}
                    <Button variant="primary" className={s.submitBtn} loading={busy}
                      disabled={busy || pendingAction !== null || !canSubmit || (needsConfidence && !confidence)}
                      onClick={() => void submit()}>
                      {en ? 'Submit' : '提交'}
                    </Button>
                  </div>
                </>
              )}
            </div>
          </>
        )}

        {showSummary && attempt && renderSummary(attempt)}
      </div>
    </Dialog>
  )
}
