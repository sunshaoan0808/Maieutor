import type { CSSProperties, ReactNode } from 'react'
import * as RPopover from '@radix-ui/react-popover'
import * as RTabs from '@radix-ui/react-tabs'
import { cx } from './controls'
import s from './overlays.module.css'

/* ==========================================================================
   Popover
   ========================================================================== */
export function Popover({
  trigger,
  children,
  open,
  onOpenChange,
  side = 'bottom',
  align = 'start',
  width,
  sideOffset = 6,
  className,
}: {
  trigger: ReactNode
  children: ReactNode
  open?: boolean
  onOpenChange?: (v: boolean) => void
  side?: 'top' | 'right' | 'bottom' | 'left'
  align?: 'start' | 'center' | 'end'
  width?: number | string
  sideOffset?: number
  className?: string
}) {
  return (
    <RPopover.Root open={open} onOpenChange={onOpenChange}>
      <RPopover.Trigger asChild>{trigger}</RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content
          side={side}
          align={align}
          sideOffset={sideOffset}
          collisionPadding={8}
          className={cx(s.popover, className)}
          style={width !== undefined ? ({ '--popover-w': typeof width === 'number' ? `${width}px` : width } as CSSProperties) : undefined}
        >
          {children}
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  )
}

export const PopoverClose = RPopover.Close


/* ==========================================================================
   Tabs
   ========================================================================== */
export function Tabs<T extends string>({
  value,
  onValueChange,
  items,
  variant = 'underline',
  children,
  className,
  listClassName,
  ariaLabel,
}: {
  value: T
  onValueChange: (v: T) => void
  items: Array<{ value: T; label: ReactNode; icon?: ReactNode; count?: number }>
  variant?: 'underline' | 'pill'
  children?: ReactNode
  className?: string
  listClassName?: string
  ariaLabel?: string
}) {
  return (
    <RTabs.Root value={value} onValueChange={v => onValueChange(v as T)} className={className}>
      <RTabs.List className={cx(s.tabsList, listClassName)} data-variant={variant} aria-label={ariaLabel}>
        {items.map(it => (
          <RTabs.Trigger key={it.value} value={it.value} className={s.tab}>
            {it.icon}
            {it.label}
            {it.count !== undefined && <span className={s.tabCount}>{it.count}</span>}
          </RTabs.Trigger>
        ))}
      </RTabs.List>
      {children}
    </RTabs.Root>
  )
}

export function TabPanel({ value, children, className }: { value: string; children: ReactNode; className?: string }) {
  return (
    <RTabs.Content value={value} className={cx(s.tabPanel, className)}>
      {children}
    </RTabs.Content>
  )
}
