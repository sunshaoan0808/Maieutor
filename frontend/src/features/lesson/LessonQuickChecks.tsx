import { useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { type LessonQuickCheck } from '../../services/lessonApi'
import { tr } from '../../i18n'
import s from './lesson.module.css'

interface LessonQuickChecksProps {
  quickChecks: LessonQuickCheck[]
}

export function LessonQuickChecks({ quickChecks }: LessonQuickChecksProps) {
  const [openIndices, setOpenIndices] = useState<Set<number>>(new Set())

  const toggle = (index: number) => {
    setOpenIndices(prev => {
      const next = new Set(prev)
      if (next.has(index)) {
        next.delete(index)
      } else {
        next.add(index)
      }
      return next
    })
  }

  return (
    <section className={s.card} aria-label={tr('先答后揭晓')}>
      <h2 className={s.cardTitle}>{tr('先答后揭晓')}</h2>
      <ul className={s.quickChecks} role="list">
        {quickChecks.map((check, index) => (
          <li key={index} className={s.quickCheckItem}>
            <p className={s.quickCheckQuestion}>{check.question}</p>
            <button
              type="button"
              className={s.quickCheckToggle}
              aria-expanded={openIndices.has(index)}
              aria-controls={`quick-check-answer-${index}`}
              onClick={() => toggle(index)}
            >
              <span>{openIndices.has(index) ? tr('收起答案') : tr('先想一想，揭晓答案')}</span>
              <ChevronDown
                size={14}
                aria-hidden
                className={openIndices.has(index) ? s.quickCheckChevronOpen : s.quickCheckChevron}
              />
            </button>
            <div
              id={`quick-check-answer-${index}`}
              className={s.quickCheckAnswer}
              hidden={!openIndices.has(index)}
            >
              <p>{check.answer}</p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}