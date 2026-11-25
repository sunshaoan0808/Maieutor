import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { ArrowLeft, Check, RotateCcw } from 'lucide-react'
import { Badge, Button, IconButton, Kbd, ProgressBar, toast } from '../../ui'
import { beginAnkiReview, reviewAnkiCard } from '../../services/ankiApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { CARD_GRADES, STATE_META, scheduleLabel, stateOf, tagsOf, type StudyCard } from './cardModel'
import s from './cards.module.css'
import { nextReviewLabel, reviewCounts, reviewSummary } from '../review/reviewFeedback'
import { trf } from '../../i18n'

/*
 * One card at a time. Space (or a click) turns the card over; 1–4 grade it.
 * A graded card slides off before the next arrives, and the session ends
 * with a tally of how it went.
 */

interface Result {
  quality: number
  title: string
  due?: string | null
}

export function StudySession({ queue, onExit, onReview }: { queue: StudyCard[]; onExit: (reviewed: number) => void; onReview?: (card: StudyCard, quality: number) => Promise<void> }) {
  const [index, setIndex] = useState(0)
  const [flipped, setFlipped] = useState(false)
  const [saving, setSaving] = useState(false)
  const [feedback, setFeedback] = useState<Result | null>(null)
  const leaving = false
  const [results, setResults] = useState<Result[]>([])
  const grading = useRef(false)
  const timer = useRef<number | undefined>(undefined)
  const mounted = useRef(true)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; window.clearTimeout(timer.current) } }, [])
  const cardRef = useRef<HTMLDivElement | null>(null)
  const current = queue[index]
  const finished = index >= queue.length

  useEffect(() => {
    cardRef.current?.focus({ preventScroll: true })
  }, [index])

  // Each time a card comes up is a new review of it.
  const currentId = current?.id
  useEffect(() => {
    if (!onReview && typeof currentId === 'number') beginAnkiReview(currentId)
  }, [index, currentId, onReview])

  const advance = () => {
    if (!grading.current) return
    window.clearTimeout(timer.current)
    grading.current = false
    setSaving(false)
    setFeedback(null)
    setFlipped(false)
    setIndex(i => i + 1)
  }

  const grade = async (quality: number) => {
    if (!current || grading.current) return
    grading.current = true
    setSaving(true)
    try {
      let due: string | null | undefined
      if (onReview) await onReview(current, quality)
      else {
        if (typeof current.id !== 'number') throw new Error('这次复习没有保存成功')
        const saved = await reviewAnkiCard(current.id, quality)
        if (!saved) throw new Error('这次复习没有保存成功')
        due = saved.due_at
      }
      if (!mounted.current) return
      const result = { quality, title: current.front, due }
      setResults(r => [...r, result])
      setFeedback(result)
      timer.current = window.setTimeout(advance, 1200)
    } catch (error) {
      grading.current = false
      if (mounted.current) {
        setSaving(false)
        toast.error(getApiErrorMessage(error, '保存失败，请重试'))
      }
    }
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (finished) return
      if (feedback && CARD_GRADES.some(g => g.hotkey === e.key)) { e.preventDefault(); advance(); return }
      const t = e.target as HTMLElement
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable) return
      if (!flipped && (e.key === ' ' || e.key === 'Enter')) {
        e.preventDefault()
        setFlipped(true)
      } else if (flipped && !saving && !leaving) {
        const g = CARD_GRADES.find(x => x.hotkey === e.key)
        if (g) {
          e.preventDefault()
          void grade(g.quality)
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (finished) {
    const { remembered, missed: again } = reviewCounts(results.map(r => r.quality))
    return (
      <div className={s.session}>
        <div className={s.done}>
          <span className={s.seal}>
            <Check aria-hidden />
            今日已毕
          </span>
          <h2 className={s.doneTitle}>这一轮做完了</h2>
          <p className={s.doneBody} data-feedback="result">{reviewSummary(results.map(r => r.quality))}</p>
          <ul data-feedback="change">{results.map((r, i) => <li key={i}>{r.title.slice(0, 80)} · {r.quality}/5 · {nextReviewLabel(r.due)}</li>)}</ul>
          {onReview && <p className={s.doneBody}>复习结果已保存在本机。联网同步后会更新下次复习时间，等待同步的卡不会重复出题。</p>}
          <ul className={s.tally}>
            <li>
              <b>{results.length}</b>
              复习
            </li>
            <li style={{ '--tally': 'var(--mx-success)' } as CSSProperties}>
              <b>{remembered}</b>
              记得
            </li>
            <li style={{ '--tally': 'var(--mx-danger)' } as CSSProperties}>
              <b>{again}</b>
              忘了
            </li>
          </ul>
          <Button data-feedback="next" variant="primary" onClick={() => onExit(results.length)}>
            回到卡组
          </Button>
        </div>
      </div>
    )
  }

  const state = stateOf(current)
  const tags = tagsOf(current)
  return (
    <div className={s.session}>
      <div className={s.progressRow}>
        <IconButton label="结束本轮" disabled={saving} onClick={() => onExit(results.length)}>
          <ArrowLeft />
        </IconButton>
        <ProgressBar className={s.progressBar} value={index / queue.length} label="本轮进度" />
        <span className={s.progressLabel}>
          {index + 1} / {queue.length}
        </span>
      </div>

      <div className={s.stage}>
        <div
          ref={cardRef}
          key={current.id}
          className={`${s.card} ${leaving ? s.leave : s.enter}`}
          data-flipped={flipped || undefined}
          role="button"
          tabIndex={0}
          aria-label={flipped ? '卡片背面' : '卡片正面，按空格翻面'}
          aria-live="polite"
          onClick={() => !flipped && setFlipped(true)}
        >
          <div className={s.face} aria-hidden={flipped}>
            <div className={s.faceTop}>
              <Badge tone={STATE_META[state].tone}>{STATE_META[state].label}</Badge>
              {tags.slice(0, 3).map(t => (
                <span key={t}>#{t}</span>
              ))}
              <span>{current.source === 'ai' ? 'AI 生成' : '手写'}</span>
            </div>
            <div className={s.faceBody}>
              <p className={s.front}>{current.front}</p>
            </div>
            <div className={s.faceHint}>
              先在心里回答，再按 <Kbd>空格</Kbd> 翻面
            </div>
          </div>
          <div className={`${s.face} ${s.back}`} aria-hidden={!flipped}>
            <div className={s.faceTop}>
              <span>答案</span>
              <span>{scheduleLabel(current)}</span>
            </div>
            <div className={s.faceBody}>
              <div>
                <p className={s.answerFront}>{current.front}</p>
                <p className={s.answer}>{current.back}</p>
                {current.note && <p className={s.note}>{current.note}</p>}
              </div>
            </div>
          </div>
        </div>
      </div>

      {feedback ? <div role="status"><p data-feedback="result">✓ 记下了</p><p data-feedback="change">{trf('记下了 · 下次：{0}', [nextReviewLabel(feedback.due)])}</p><Button data-feedback="next" onClick={advance}>继续</Button></div> : flipped ? (
        <div className={s.grades} role="group" aria-label="这张卡记得多少">
          {CARD_GRADES.map(g => (
            <button key={g.key} type="button" className={s.grade} data-g={g.key} disabled={saving || leaving} onClick={() => void grade(g.quality)}>
              <span className={s.gradeTop}>
                {g.label}
                <Kbd>{g.hotkey}</Kbd>
              </span>
              <span className={s.gradeHint}>{g.hint}</span>
            </button>
          ))}
        </div>
      ) : (
        <div className={s.flipRow}>
          <Button variant="secondary" icon={<RotateCcw />} onClick={() => setFlipped(true)}>
            翻面看答案
          </Button>
        </div>
      )}
    </div>
  )
}
