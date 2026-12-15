import type { ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { cx } from '../../ui'
import s from './landing.module.css'

interface TourSectionProps {
  id: string
  icon: LucideIcon
  title: string
  label: string
  summary: string
  children: ReactNode
  bodyClassName?: string
}

export function TourSection({ id, icon: Icon, label, title, summary, children, bodyClassName }: TourSectionProps) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className={s.tourSection} data-reveal="true">
      <div className={s.container}>
        <div className={s.tourHeading}>
          <div>
            <span className={s.sectionIndex}><Icon aria-hidden size={16} />{label}</span>
            <h2 className={s.sectionTitle} id={`${id}-title`}>{title}</h2>
          </div>
          <p className={s.sectionLead}>{summary}</p>
        </div>
        <div className={cx(s.tourBody, bodyClassName)}>{children}</div>
      </div>
    </section>
  )
}
