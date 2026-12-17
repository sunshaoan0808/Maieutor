import { lazy, Suspense, useState } from 'react'
import { Button } from '../../ui'
import { getLocale } from '../../i18n'
import type { DrawMode } from '../../services/interactiveChallengeApi'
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
  const [openMode, setOpenMode] = useState<'challenge' | DrawMode | null>(null)
  const [drawMode, setDrawMode] = useState<DrawMode>('mixed')
  if (!chapterId) return null
  const en = getLocale() === 'en-US'
  const drawOptions: Array<{ value: DrawMode; zh: string; en: string }> = [
    { value: 'mixed', zh: '混合', en: 'Mixed' },
    { value: 'cards', zh: '知识卡', en: 'Cards' },
    { value: 'questions', zh: '互动题', en: 'Questions' },
  ]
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
          <Button variant="primary" block onClick={() => setOpenMode('challenge')}>
            {en ? 'Start challenge' : '开始挑战'}
          </Button>
        </div>
        <div className={s.drawPanel}>
          <div className={s.drawHeader}>
            <span className={s.drawTitle}>{en ? 'Draw mode' : '抽卡模式'}</span>
            <span className={s.drawMeta}>
              {en ? '5 cards / 5 questions / mixed · 2 min' : '每轮 5 张 · 零散时间'}
            </span>
          </div>
          <div className={s.modeTabs} role="group" aria-label={en ? 'Draw type' : '抽卡类型'}>
            {drawOptions.map(option => (
              <button
                key={option.value}
                type="button"
                className={s.modeTab}
                data-active={drawMode === option.value || undefined}
                aria-pressed={drawMode === option.value}
                onClick={() => setDrawMode(option.value)}
              >
                {en ? option.en : option.zh}
              </button>
            ))}
          </div>
          <Button variant="secondary" block onClick={() => setOpenMode(drawMode)}>
            {en ? 'Draw 5' : '抽 5 张'}
          </Button>
        </div>
      </section>
      {openMode && (
        <Suspense fallback={null}>
          <ChallengeDialog
            open={openMode !== null}
            onOpenChange={value => setOpenMode(value ? openMode : null)}
            chapterId={chapterId}
            chapterTitle={chapterTitle}
            studySessionId={studySessionId}
            mode={openMode}
          />
        </Suspense>
      )}
    </>
  )
}
