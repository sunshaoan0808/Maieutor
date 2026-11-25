import { useId, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { Button, Textarea } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { appendQuestionSet } from '../../services/conversationApi'
import s from './coach.module.css'

type Prompt = { id: number; text: string; format: 'free_text' }
type Source = { question_id: number; material_id: number; chapter_id: number; revision: string }
type QuestionSet = {
  block_id: string
  title: string
  questions: Prompt[]
  source_refs: Source[]
}

const positiveInt = (value: unknown): value is number => Number.isSafeInteger(value) && Number(value) > 0
const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

function isQuestionSet(value: unknown): value is QuestionSet {
  if (!isRecord(value)) return false
  const { version, kind, action, block_id, title, questions, source_refs } = value
  return version === 1 && kind === 'question_set' && action === 'append_to_draft'
    && typeof block_id === 'string' && /^[a-f\d-]{36}$/.test(block_id)
    && typeof title === 'string' && title.length > 0 && title.length <= 80
    && Array.isArray(questions) && questions.length >= 1 && questions.length <= 4
    && questions.every(q => isRecord(q) && positiveInt(q.id) && q.format === 'free_text'
      && typeof q.text === 'string' && q.text.length > 0 && Array.from(q.text).length <= 1200)
    && new Set(questions.map(q => q.id)).size === questions.length
    && Array.isArray(source_refs) && source_refs.length === questions.length
    && source_refs.every((ref, i) => isRecord(ref) && ref.question_id === questions[i].id
      && positiveInt(ref.material_id) && positiveInt(ref.chapter_id)
      && typeof ref.revision === 'string' && /^[a-f\d]{16}$/.test(ref.revision))
}

export function readQuestionSets(raw: unknown): QuestionSet[] {
  return Array.isArray(raw) ? raw.slice(0, 4).filter(isQuestionSet) : []
}

const MAX_ANSWER = 2000

function readAnswers(key: string): Record<number, string> {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(key) ?? '{}')
    const answers: Record<number, string> = {}
    if (isRecord(value)) {
      for (const [id, text] of Object.entries(value)) {
        if (/^\d+$/.test(id) && typeof text === 'string' && text.length <= MAX_ANSWER) answers[Number(id)] = text
      }
    }
    return answers
  } catch { return {} }
}

const sourceLabel = (source: Source) => `资料 #${source.material_id} · 题目 #${source.question_id} · ${source.revision.slice(0, 8)}`

export function QuestionSetCard({ block, userId, conversationId, messageId, onAppend }: {
  block: QuestionSet
  userId: number
  conversationId: number
  messageId: number
  onAppend: (fragment: string, sourceId: string) => boolean
}) {
  const titleId = useId()
  const sourceId = `${conversationId}:${messageId}:${block.block_id}`
  const storageKey = `mnemox.question-answers:${userId}:${sourceId}`
  const [answers, setAnswers] = useState(() => readAnswers(storageKey))
  const [feedback, setFeedback] = useState('')
  const draft = block.questions.map((question, index) => {
    const answer = answers[question.id]?.trim()
    return answer ? `Q${index + 1}（${sourceLabel(block.source_refs[index])}）\n${answer}` : ''
  }).filter(Boolean).join('\n\n')

  return (
    <section className={s.questionSet} aria-labelledby={titleId}>
      <h3 id={titleId}>{block.title}</h3>
      {block.questions.map((question, index) => (
        <label key={question.id} className={s.questionPrompt}>
          <span id={`${titleId}-q${index}`}>{index + 1}. {question.text}</span>
          <span className={s.questionSource}>{sourceLabel(block.source_refs[index])}</span>
          <Textarea
            aria-label={`第 ${index + 1} 题答案`}
            aria-describedby={`${titleId}-q${index}`}
            maxLength={MAX_ANSWER}
            value={answers[question.id] ?? ''}
            rows={2}
            onChange={event => {
              const next = { ...answers, [question.id]: event.target.value }
              setAnswers(next)
              setFeedback('')
              try { sessionStorage.setItem(storageKey, JSON.stringify(next)) }
              catch { setFeedback('本次填写只能在当前页面保留。') }
            }}
          />
        </label>
      ))}
      <div className={s.questionActions}>
        <Button size="sm" variant="soft" disabled={!draft} onClick={() =>
          setFeedback(onAppend(draft, sourceId) ? '已填入草稿，可以继续修改。' : '草稿已包含这张题卡，或对话正在处理。')
        }>填入聊天草稿</Button>
        {feedback && <span role="status">{feedback}</span>}
      </div>
    </section>
  )
}

export function AddQuestionSet({ conversationId, refresh }: { conversationId: number; refresh: () => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const request = useRef('')
  const submitting = useRef(false)
  const location = useLocation()
  const goalParam = new URLSearchParams(location.search).get('view')
  const goalMatch = location.pathname === '/roadmap' && /^goal:(\d+)$/.exec(goalParam ?? '')
  const goalId = goalMatch ? Number(goalMatch[1]) : undefined
  const create = async () => {
    if (submitting.current) return
    submitting.current = true
    setBusy(true)
    setError('')
    try {
      request.current ||= crypto.randomUUID()
      await appendQuestionSet(conversationId, request.current, goalId)
      await refresh()
      request.current = ''
    } catch (err) {
      setError(getApiErrorMessage(err, '题卡加载失败，请重试'))
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }
  return (
    <div className={s.addQuestions}>
      <Button size="sm" variant="ghost" loading={busy} onClick={() => void create()}>从资料出题</Button>
      {error && <p role="alert">{error}</p>}
    </div>
  )
}
