import { useQuery } from '@tanstack/react-query'
import { ArrowRight, GraduationCap } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { Button, Notice, Skeleton } from '../../ui'
import { usePageChrome } from '../../app/shell/shellStore'
import { qk } from '../../app/queryClient'
import { getCourses, type CourseItem } from '../../services/courseApi'
import { tr } from '../../i18n'
import { CourseCard, courseEntryPath } from './CourseCard'
import s from '../today/today.module.css'

export function CoursesPage() {
  const navigate = useNavigate()
  const courses = useQuery({
    queryKey: qk.courses,
    queryFn: getCourses,
    staleTime: 60_000,
  })

  usePageChrome({ title: tr('课程') })

  const openCourse = (course: CourseItem) => {
    navigate(courseEntryPath(course))
  }

  if (courses.isError) {
    return (
      <div className={s.page}>
        <Notice tone="danger" title={tr('课程暂时没能加载')}>
          {tr('确认后端已启动后再试一次。')}
        </Notice>
      </div>
    )
  }

  const list = courses.data?.courses ?? []

  return (
    <div className={s.page}>
      <div className={s.bentoGrid}>
        <div className={s.colMain}>
          {courses.isLoading ? (
            <>
              <Skeleton height={172} radius={18} />
              <Skeleton height={172} radius={18} />
            </>
          ) : list.length === 0 ? (
            <section className={s.bentoCard} aria-label={tr('课程')}>
              <div className={s.cardHead}>
                <div className={s.cardTitleWrap}>
                  <GraduationCap size={16} aria-hidden />
                  <h2 className={s.cardTitle}>{tr('还没有课程')}</h2>
                </div>
              </div>
              <p className={s.helloSub}>{tr('建第一门课，从一本资料开始。')}</p>
              <Button variant="primary" iconRight={<ArrowRight size={14} />} onClick={() => navigate('/materials')}>
                {tr('去资料库建第一门课')}
              </Button>
            </section>
          ) : (
            list.map(course => (
              <CourseCard
                key={course.goal_id}
                course={course}
                onContinue={() => openCourse(course)}
              />
            ))
          )}
        </div>
      </div>
    </div>
  )
}
