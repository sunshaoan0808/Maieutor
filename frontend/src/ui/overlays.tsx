import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import * as RDialog from '@radix-ui/react-dialog'
import * as RAlert from '@radix-ui/react-alert-dialog'
import { CircleHelp, TriangleAlert, X } from 'lucide-react'
import { Button, IconButton, cx } from './controls'
import s from './overlays.module.css'

/* ==========================================================================
   Dialog
   ========================================================================== */
export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  footerStart,
  plainFooter,
  width = 32,
  hideClose,
  className,
  onOpenAutoFocus,
  preventOutsideClose,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  title: ReactNode
  description?: ReactNode
  children?: ReactNode
  footer?: ReactNode
  footerStart?: ReactNode
  plainFooter?: boolean
  /** width in rem */
  width?: number
  hideClose?: boolean
  className?: string
  onOpenAutoFocus?: (e: Event) => void
  preventOutsideClose?: boolean
}) {
  return (
    <RDialog.Root open={open} onOpenChange={onOpenChange}>
      <RDialog.Portal>
        <RDialog.Overlay className={s.overlay} />
        <RDialog.Content
          className={cx(s.dialog, className)}
          style={{ '--dialog-w': `${width}rem` } as CSSProperties}
          onOpenAutoFocus={onOpenAutoFocus}
          onPointerDownOutside={preventOutsideClose ? e => e.preventDefault() : undefined}
        >
          <div className={s.dialogHead}>
            <div className={s.dialogHeadText}>
              <RDialog.Title className={s.dialogTitle}>{title}</RDialog.Title>
              {description ? (
                <RDialog.Description className={s.dialogDesc}>{description}</RDialog.Description>
              ) : (
                <RDialog.Description className="mx-visually-hidden">{typeof title === 'string' ? title : '对话框'}</RDialog.Description>
              )}
            </div>
            {!hideClose && (
              <RDialog.Close asChild>
                <IconButton label="关闭" size="sm" noTooltip>
                  <X />
                </IconButton>
              </RDialog.Close>
            )}
          </div>
          {children !== undefined && <div className={s.dialogBody}>{children}</div>}
          {footer && (
            <div className={s.dialogFoot} data-plain={plainFooter || undefined}>
              {footerStart && <span className={s.dialogFootStart}>{footerStart}</span>}
              {footer}
            </div>
          )}
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  )
}

/* ==========================================================================
   Drawer (side sheet)
   ========================================================================== */
export function Drawer({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  width = 30,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  title: ReactNode
  description?: ReactNode
  children?: ReactNode
  footer?: ReactNode
  width?: number
}) {
  return (
    <RDialog.Root open={open} onOpenChange={onOpenChange}>
      <RDialog.Portal>
        <RDialog.Overlay className={s.overlay} />
        <RDialog.Content className={s.drawer} style={{ '--drawer-w': `${width}rem` } as CSSProperties}>
          <div className={s.dialogHead}>
            <div className={s.dialogHeadText}>
              <RDialog.Title className={s.dialogTitle}>{title}</RDialog.Title>
              {description ? (
                <RDialog.Description className={s.dialogDesc}>{description}</RDialog.Description>
              ) : (
                <RDialog.Description className="mx-visually-hidden">{typeof title === 'string' ? title : '侧边面板'}</RDialog.Description>
              )}
            </div>
            <RDialog.Close asChild>
              <IconButton label="关闭" size="sm" noTooltip>
                <X />
              </IconButton>
            </RDialog.Close>
          </div>
          <div className={s.dialogBody}>{children}</div>
          {footer && <div className={s.dialogFoot}>{footer}</div>}
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  )
}

/* ==========================================================================
   Confirm — controlled alert dialog
   ========================================================================== */
export function Confirm({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = '确认',
  cancelLabel = '取消',
  tone = 'default',
  onConfirm,
  children,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  title: ReactNode
  description?: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  tone?: 'default' | 'danger'
  onConfirm: () => void | Promise<void>
  children?: ReactNode
}) {
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try {
      await onConfirm()
      onOpenChange(false)
    } catch {
      /* caller reports the error; keep the dialog open for another attempt */
    } finally {
      setBusy(false)
    }
  }
  return (
    <RAlert.Root open={open} onOpenChange={v => !busy && onOpenChange(v)}>
      <RAlert.Portal>
        <RAlert.Overlay className={s.overlay} />
        <RAlert.Content className={s.dialog} style={{ '--dialog-w': '27rem' } as CSSProperties}>
          <div className={s.dialogHead} style={{ paddingBottom: 0 }}>
            <span className={s.confirmIcon} data-tone={tone === 'danger' ? 'danger' : undefined} aria-hidden>
              {tone === 'danger' ? <TriangleAlert /> : <CircleHelp />}
            </span>
            <div className={s.dialogHeadText}>
              <RAlert.Title className={s.dialogTitle}>{title}</RAlert.Title>
              {description ? (
                <RAlert.Description className={s.dialogDesc}>{description}</RAlert.Description>
              ) : (
                <RAlert.Description className="mx-visually-hidden">请确认此操作</RAlert.Description>
              )}
            </div>
          </div>
          {children && <div className={s.dialogBody}>{children}</div>}
          <div className={s.dialogFoot} data-plain>
            <RAlert.Cancel asChild>
              <Button variant="ghost" disabled={busy}>
                {cancelLabel}
              </Button>
            </RAlert.Cancel>
            <Button
              variant={tone === 'danger' ? 'dangerSolid' : 'primary'}
              loading={busy}
              onClick={e => {
                e.preventDefault()
                void run()
              }}
            >
              {confirmLabel}
            </Button>
          </div>
        </RAlert.Content>
      </RAlert.Portal>
    </RAlert.Root>
  )
}


/* ==========================================================================
   Dropdown menu (lightweight, no Radix popper)
   ========================================================================== */
export interface MenuEntry {
  key: string
  label?: ReactNode
  icon?: ReactNode
  hint?: ReactNode
  tone?: 'danger'
  disabled?: boolean
  onSelect?: () => void
  type?: 'separator' | 'label'
}

export function Menu({
  trigger,
  items,
  align = 'end',
  side = 'bottom',
  minWidth,
}: {
  trigger: ReactNode
  items: MenuEntry[]
  align?: 'start' | 'center' | 'end'
  side?: 'top' | 'right' | 'bottom' | 'left'
  minWidth?: number
}) {
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: -9999, left: -9999 })
  const anchorRef = useRef<HTMLSpanElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const itemRefs = useRef<Array<HTMLDivElement | null>>([])

  useEffect(() => {
    if (!open) return
    const onDocPointer = (e: PointerEvent) => {
      const target = e.target as Node
      if (anchorRef.current?.contains(target) || menuRef.current?.contains(target)) return
      setOpen(false)
    }
    const onDocKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopImmediatePropagation()
        setOpen(false)
      }
    }
    const onResize = () => setOpen(false)
    document.addEventListener('pointerdown', onDocPointer, true)
    // Window capture runs before Radix Dialog's document-capture Escape handler,
    // so Escape closes only the top-most menu rather than the dialog underneath.
    window.addEventListener('keydown', onDocKey, true)
    window.addEventListener('resize', onResize)
    return () => {
      document.removeEventListener('pointerdown', onDocPointer, true)
      window.removeEventListener('keydown', onDocKey, true)
      window.removeEventListener('resize', onResize)
    }
  }, [open])

  useLayoutEffect(() => {
    if (!open) return
    const anchor = (anchorRef.current?.firstElementChild as HTMLElement | null) ?? anchorRef.current
    const menu = menuRef.current
    if (!anchor || !menu) return
    const a = anchor.getBoundingClientRect()
    const m = menu.getBoundingClientRect()
    const gap = 6
    let top = side === 'top' ? a.top - m.height - gap : side === 'bottom' ? a.bottom + gap : a.top + (a.height - m.height) / 2
    let left = side === 'left' ? a.left - m.width - gap : side === 'right' ? a.right + gap : a.left + (a.width - m.width) / 2
    if (side === 'bottom' || side === 'top') {
      left = align === 'start' ? a.left : align === 'end' ? a.right - m.width : a.left + (a.width - m.width) / 2
      if (side === 'bottom' && top + m.height > window.innerHeight - 8) top = Math.max(8, a.top - m.height - gap)
    } else {
      top = align === 'start' ? a.top : align === 'end' ? a.bottom - m.height : a.top + (a.height - m.height) / 2
      if (side === 'right' && left + m.width > window.innerWidth - 8) left = Math.max(8, a.left - m.width - gap)
    }
    left = Math.max(8, Math.min(left, window.innerWidth - m.width - 8))
    top = Math.max(8, Math.min(top, window.innerHeight - m.height - 8))
    setPos({ top, left })
  }, [open, side, align, items.length])

  const actionable = items.map((it, i) => (it.type === 'separator' || it.type === 'label' || it.disabled ? -1 : i)).filter(i => i >= 0)

  useEffect(() => {
    if (open && active >= 0) itemRefs.current[active]?.focus()
  }, [open, active])
  const move = (dir: 1 | -1) => {
    if (!actionable.length) return
    const idx = actionable.indexOf(active)
    const next = idx < 0 ? (dir === 1 ? 0 : actionable.length - 1) : (idx + dir + actionable.length) % actionable.length
    setActive(actionable[next])
  }
  const select = (item: MenuEntry) => {
    if (item.disabled) return
    setOpen(false)
    setActive(-1)
    item.onSelect?.()
  }
  const onTriggerKey = (e: ReactKeyboardEvent) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      setOpen(true)
      if (e.key === 'ArrowUp') setActive(actionable.length ? actionable[actionable.length - 1] : -1)
      else setActive(actionable.length ? actionable[0] : -1)
    }
  }
  const onMenuKey = (e: ReactKeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); move(1) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1) }
    else if (e.key === 'Escape') { e.preventDefault(); setOpen(false) }
    else if (e.key === 'Enter' && active >= 0) { const item = items[active]; if (item) select(item) }
  }

  return (
    <>
      <span
        ref={anchorRef}
        style={{ display: 'contents' }}
        onPointerDown={() => setOpen(true)}
        onClick={() => { if (!open) setOpen(true) }}
        onKeyDown={open ? onMenuKey : onTriggerKey}
      >
        {trigger}
      </span>
      {open && typeof document !== 'undefined' && createPortal(
        <div
          ref={menuRef}
          role="menu"
          className={s.menu}
          style={{ position: 'fixed', top: pos.top, left: pos.left, ...(minWidth ? { minWidth } : null) }}
          onKeyDown={onMenuKey}
        >
          {items.map((item, index) => {
            if (item.type === 'separator') return <div key={item.key} role="separator" className={s.menuSeparator} />
            if (item.type === 'label') return <div key={item.key} className={s.menuLabel}>{item.label}</div>
            return (
              <div
                key={item.key}
                ref={el => { itemRefs.current[index] = el }}
                role="menuitem"
                tabIndex={-1}
                className={s.menuItem}
                data-tone={item.tone}
                data-highlighted={active === index ? '' : undefined}
                data-disabled={item.disabled ? '' : undefined}
                aria-disabled={item.disabled || undefined}
                onMouseEnter={() => setActive(index)}
                onMouseLeave={() => setActive(-1)}
                onClick={() => select(item)}
              >
                {item.icon}
                <span>{item.label}</span>
                {item.hint && <span className={s.menuItemHint}>{item.hint}</span>}
              </div>
            )
          })}
        </div>,
        document.body,
      )}
    </>
  )
}
