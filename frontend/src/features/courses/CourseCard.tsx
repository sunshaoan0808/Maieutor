import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Button } from '../../ui'
import { tr, trf } from '../../i18n'
import type { CourseItem, NextAction } from '../../services/courseApi'
import s from '../today/today.module.css'

export interface CourseCardProps {
  course: CourseItem
  nextAction?: NextAction | null
  onContinue: () => void
}

/** A course always opens its next lesson when one exists, otherwise the source material. */
export function courseEntryPath(course: Pick<CourseItem, 'goal_id' | 'material_id' | 'next_chapter'>): string {
  if (course.next_chapter?.id) return `/lesson/${course.goal_id}/${course.next_chapter.id}`
  return course.material_id ? `/materials/${course.material_id}` : '/materials'
}

export function CourseCard({ course, nextAction, onContinue }: CourseCardProps) {
  const { done, total, percent } = course.progress
  const chapter = course.current_chapter ?? course.next_chapter
  const minutes = course.next_chapter?.est_minutes ?? 25
  const cta = chapter
    ? course.current_chapter
      ? trf('继续学 · {0}（{1} 分钟）', [chapter.title, minutes])
      : trf('开始学习 · {0}（{1} 分钟）', [chapter.title, minutes])
    : tr('开始学习')

  return (
    <section className={s.bentoCard} aria-label={tr('主课程')}>
      <div className={s.cardHead}>
        <div className={s.cardTitleWrap}>
          <h2 className={s.cardTitle}>{course.title}</h2>
          <span className={s.cardMeta}>
            {total > 0 ? trf('第 {0}/{1} 章', [done, total]) : tr('暂无章节')}
          </span>
        </div>
        <Link to="/courses" className={s.cardActionLink}>
          <span>{tr('我的课程')}</span>
          <ArrowRight size={13} aria-hidden />
        </Link>
      </div>

      {course.material_title && (
        <p className={s.helloSub} style={{ margin: '0 0 0.75rem', fontSize: 'var(--mx-type-caption)' }}>
          {course.material_title}
        </p>
      )}

      <div
        className={s.projTrack}
        role="progressbar"
        aria-label={tr('课程进度')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
      >
        <div className={s.projFill} style={{ width: `${percent}%` }} />
      </div>

      <div style={{ marginTop: '0.875rem' }}>
        <Button
          variant="primary"
          iconRight={<ArrowRight size={14} />}
          onClick={onContinue}
          data-next-action={nextAction?.kind}
        >
          {cta}
        </Button>
      </div>
    </section>
  )
}
