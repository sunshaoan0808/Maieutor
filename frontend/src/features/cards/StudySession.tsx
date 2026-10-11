import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { ArrowLeft, Check, RotateCcw } from 'lucide-react'
import { Badge, Button, IconButton, Kbd, ProgressBar, toast } from '../../ui'
import { beginAnkiReview, reviewAnkiCard } from '../../services/ankiApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { CARD_GRADES, STATE_META, scheduleLabel, stateOf, tagsOf, type StudyCard } from './cardModel'
import s from './cards.module.css'

/*
 * One card at a time. Space (or a click) turns the card over; 1–4 grade it.
 * A graded card slides off before the next arrives, and the session ends
 * with a tally of how it went.
 */

interface Result {
  quality: number
}

export function StudySession({ queue, onExit, onReview }: { queue: StudyCard[]; onExit: (reviewed: number) => void; onReview?: (card: StudyCard, quality: number) => Promise<void> }) {
  const [index, setIndex] = useState(0)
  const [flipped, setFlipped] = useState(false)
  const [saving, setSaving] = useState(false)
  const [leaving, setLeaving] = useState(false)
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

  const grade = async (quality: number) => {
    if (!current || grading.current) return
    grading.current = true
    setSaving(true)
    try {
      if (onReview) await onReview(current, quality)
      else if (typeof current.id !== 'number' || !await reviewAnkiCard(current.id, quality)) throw new Error('这次复习没有保存成功')
      if (!mounted.current) return
      setResults(r => [...r, { quality }])
      setLeaving(true)
      timer.current = window.setTimeout(
        () => {
          grading.current = false
          setSaving(false)
          setLeaving(false)
          setFlipped(false)
          setIndex(i => i + 1)
        },
        window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 280,
      )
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
    const remembered = results.filter(r => r.quality >= 4).length
    const again = results.filter(r => r.quality < 3).length
    return (
      <div className={s.session}>
        <div className={s.done}>
          <span className={s.seal}>
            <Check aria-hidden />
            今日已毕
          </span>
          <h2 className={s.doneTitle}>这一轮做完了</h2>
          <p className={s.doneBody}>
            {again > 0
              ? `有 ${again} 张忘了，它们会比别的卡更早回来。这不是退步，是间隔复习在帮你把薄弱的地方补牢。`
              : '每一张都想起来了。间隔会按你的表现拉长，下次见面会更晚一些。'}
          </p>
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
          <Button variant="primary" onClick={() => onExit(results.length)}>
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

      {flipped ? (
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
