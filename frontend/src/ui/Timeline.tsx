import { Children, cloneElement, isValidElement, useState, type ReactElement, type ReactNode } from 'react'
import { ChevronDown } from 'lucide-react'
import { cx } from './controls'
import s from './timeline.module.css'

export type StepStatus = 'done' | 'running' | 'error' | 'waiting'

export interface TimelineStepProps {
  verb: ReactNode
  meta?: ReactNode
  monoMeta?: boolean
  tail?: ReactNode
  status?: StepStatus
  defaultOpen?: boolean
  card?: boolean
  children?: ReactNode
  className?: string
  connectUp?: boolean
  connectDown?: boolean
}

export function TimelineStep({
  verb,
  meta,
  monoMeta,
  tail,
  status = 'done',
  defaultOpen = false,
  card = false,
  children,
  className,
  connectUp = false,
  connectDown = false,
}: TimelineStepProps) {
  const [open, setOpen] = useState(defaultOpen)
  const collapsible = children !== undefined && children !== null

  const headerInner = (
    <>
      <span className={s.line}>
        <span className={s.verb} data-status={status === 'error' ? 'error' : undefined}>
          {verb}
        </span>
        {meta && (
          <span className={s.meta} data-mono={monoMeta || undefined}>
            {meta}
          </span>
        )}
      </span>
      {tail && (
        <span className={s.tail} data-status={status === 'error' ? 'error' : undefined}>
          {tail}
        </span>
      )}
      {collapsible && (
        <span className={s.chev} data-open={open || undefined} aria-hidden>
          <ChevronDown />
        </span>
      )}
    </>
  )

  return (
    <div
      className={cx(s.step, className)}
      data-up={connectUp || undefined}
      data-down={connectDown || (collapsible && open) || undefined}
    >
      <span className={s.node} aria-hidden>
        <i className={s.dot} data-status={status} />
      </span>
      {collapsible ? (
        <button type="button" className={s.head} aria-expanded={open} onClick={() => setOpen(v => !v)}>
          {headerInner}
        </button>
      ) : (
        <div className={s.head}>{headerInner}</div>
      )}
      {collapsible && open && (
        <div className={s.body}>{card ? <div className={s.card}>{children}</div> : children}</div>
      )}
    </div>
  )
}

export function Timeline({ children, className }: { children: ReactNode; className?: string }) {
  const items = Children.toArray(children).filter(Boolean)
  const total = items.length
  return (
    <div className={cx(s.timeline, className)}>
      {items.map((child, idx) => {
        if (isValidElement<TimelineStepProps>(child)) {
          return cloneElement(child as ReactElement<TimelineStepProps>, {
            connectUp: child.props.connectUp ?? idx > 0,
            connectDown: child.props.connectDown ?? idx < total - 1,
          })
        }
        return child
      })}
    </div>
  )
}
