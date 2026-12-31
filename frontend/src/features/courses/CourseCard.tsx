import { ArrowRight } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'
import { Button } from '../../ui'
import { tr, trf } from '../../i18n'
import type { CourseItem, NextAction } from '../../services/courseApi'
import type { TodayPrimaryAction } from '../../services/todayApi'
import s from '../today/today.module.css'

export interface CourseCardProps {
  course: CourseItem
  nextAction?: NextAction | null
  onContinue: () => void
  primaryAction?: TodayPrimaryAction | null
}

/** A course always opens its next lesson when one exists, otherwise the source material. */
export function courseEntryPath(course: Pick<CourseItem, 'goal_id' | 'material_id' | 'next_chapter'>): string {
  if (course.next_chapter?.id) return `/lesson/${course.goal_id}/${course.next_chapter.id}`
  return course.material_id ? `/materials/${course.material_id}` : '/materials'
}

export function CourseCard({ course, nextAction, onContinue, primaryAction }: CourseCardProps) {
  const { done, total, percent } = course.progress
  const chapter = course.current_chapter ?? course.next_chapter
  const minutes = course.next_chapter?.est_minutes ?? 25
  const actionKind = nextAction?.kind ?? 'lesson'
  const isLessonAction = actionKind === 'lesson'
  const navigate = useNavigate()
  
  // 当有服务端主行动时，使用主行动的 CTA 和路由
  const hasPrimaryAction = Boolean(primaryAction)
  const pa = primaryAction // narrowed reference
  const cta = hasPrimaryAction ? pa!.cta : (
    actionKind === 'task'
      ? tr('开始这一项')
      : actionKind === 'review'
        ? tr('去复习')
        : actionKind === 'done'
          ? tr('找教练复盘')
          : actionKind === 'create_course'
            ? tr('建第一门课')
            : chapter
              ? course.current_chapter
                ? trf('继续学 · {0} 分钟', [minutes])
                : trf('开始学习 · {0} 分钟', [minutes])
              : tr('开始学习')
  )
  const onPrimaryActionClick = hasPrimaryAction ? () => navigate(pa!.route) : onContinue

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

      {hasPrimaryAction ? (
        <>
          <span className={s.nextStepBadge}>{pa!.badge || tr('下一步')}</span>
          <p className={s.nextChapter}>{pa!.title}</p>
          <p className={s.nextActionSub}>{pa!.handoff}</p>
        </>
      ) : nextAction && !isLessonAction ? (
        <>
          <span className={s.nextStepBadge}>{tr('下一步')}</span>
          <p className={s.nextChapter}>{nextAction.title}</p>
          <p className={s.nextActionSub}>{nextAction.subtitle}</p>
        </>
      ) : (
        chapter && (
          <p className={s.nextChapter}>
            {course.current_chapter ? tr('进行中：') : tr('下一课：')}
            {chapter.title}
          </p>
        )
      )}

      <div style={{ marginTop: chapter || nextAction || hasPrimaryAction ? '0.625rem' : '0.875rem' }}>
        <Button
          variant="primary"
          iconRight={<ArrowRight size={14} />}
          onClick={onPrimaryActionClick}
          data-next-action={nextAction?.kind}
        >
          {cta}
        </Button>
      </div>
    </section>
  )
}