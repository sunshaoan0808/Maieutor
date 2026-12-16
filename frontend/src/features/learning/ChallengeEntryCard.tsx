import { lazy, Suspense, useState } from 'react'
import { Button } from '../../ui'
import { getLocale } from '../../i18n'
import s from './ChallengeEntryCard.module.css'

const ChallengeDialog = lazy(() => import('./InteractiveChallengeDialog').then(module => ({ default: module.InteractiveChallengeDialog })))

export interface ChallengeEntryCardProps {
  chapterId: number | null | undefined
  chapterTitle?: string | null
  studySessionId?: number | null
  variant?: 'today' | 'lesson'
}

export function ChallengeEntryCard({
  chapterId,
  chapterTitle,
  studySessionId,
  variant = 'today',
}: ChallengeEntryCardProps) {
  const [open, setOpen] = useState(false)
  if (!chapterId) return null
  const en = getLocale() === 'en-US'
  return (
    <>
      <section className={s.card} data-variant={variant}>
        <p className={s.eyebrow}>{en ? '3-MINUTE CHALLENGE' : '3 分钟挑战'}</p>
        <h3 className={s.title}>{en ? 'Read less, do more' : '读完不如做会'}</h3>
        <p className={s.body}>
          {en
            ? '5 interactive questions · choice / fill-in / ordering / matching / spot the error, about 3 minutes'
            : '5 道互动题 · 选择 / 填空 / 排序 / 配对 / 挑错，约 3 分钟'}
        </p>
        <div className={s.action}>
          <Button variant="primary" block onClick={() => setOpen(true)}>
            {en ? 'Start challenge' : '开始挑战'}
          </Button>
        </div>
      </section>
      {open && (
        <Suspense fallback={null}>
          <ChallengeDialog
            open={open}
            onOpenChange={setOpen}
            chapterId={chapterId}
            chapterTitle={chapterTitle}
            studySessionId={studySessionId}
          />
        </Suspense>
      )}
    </>
  )
}
