import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type FocusEvent,
  type PointerEvent,
  type ReactNode,
} from 'react'
import { ArrowUpRight, ChevronDown, ChevronRight, Pencil } from 'lucide-react'
import { Spinner, cx } from './controls'
import { Menu, type MenuEntry } from './overlays'
import s from './craft.module.css'

/* ==========================================================================
   SplitAction — unified ink/paper pill with independent primary & companion halves
   ========================================================================== */
export interface SplitActionProps {
  label: ReactNode
  icon?: ReactNode
  accent?: 'live'
  tone?: 'ink' | 'paper'
  size?: 'sm' | 'md'
  loading?: boolean
  disabled?: boolean
  onClick: () => void
  /** Option A: companion icon/text button on right half */
  secondary?: {
    label?: ReactNode
    icon?: ReactNode
    ariaLabel: string
    title?: string
    disabled?: boolean
    onClick: () => void
  }
  /** Option B: Radix Menu dropdown on right half */
  menu?: {
    items: MenuEntry[]
    ariaLabel: string
    align?: 'start' | 'center' | 'end'
    side?: 'top' | 'bottom' | 'left' | 'right'
  }
  className?: string
}

export function SplitAction({
  label,
  icon,
  accent,
  tone = 'ink',
  size = 'md',
  loading,
  disabled,
  onClick,
  secondary,
  menu,
  className,
}: SplitActionProps) {
  const hasCompanion = Boolean(secondary || menu)
  const [spinnerReady, setSpinnerReady] = useState(false)
  useEffect(() => {
    if (!loading) {
      setSpinnerReady(false)
      return
    }
    const timer = window.setTimeout(() => setSpinnerReady(true), 180)
    return () => window.clearTimeout(timer)
  }, [loading])

  return (
    <div
      className={cx(s.split, className)}
      data-tone={tone}
      data-size={size}
      data-busy={loading || undefined}
      data-disabled={disabled || undefined}
    >
      <button
        type="button"
        className={s.splitPrimary}
        data-solo={!hasCompanion || undefined}
        data-spinner={spinnerReady || undefined}
        disabled={disabled}
        aria-busy={loading || undefined}
        aria-disabled={loading || undefined}
        onClick={event => {
          if (loading) {
            event.preventDefault()
            event.stopPropagation()
            return
          }
          onClick()
        }}
      >
        <span className={s.splitLabel}>
          {accent === 'live' && <span className={s.splitAccentDot} aria-hidden />}
          {icon ? (
            <span className={s.splitIconSlot} data-spinning={spinnerReady || undefined} aria-hidden>
              <span className={s.splitIconIdle}>{icon}</span>
              <span className={s.splitIconSpin}>
                <Spinner size={size === 'sm' ? 13 : 15} />
              </span>
            </span>
          ) : null}
          {label}
        </span>
        {!icon && spinnerReady && (
          <span className={s.splitSpinner}>
            <Spinner size={size === 'sm' ? 13 : 15} />
          </span>
        )}
      </button>

      {hasCompanion && <span className={s.splitDivider} aria-hidden />}

      {secondary ? (
        <button
          type="button"
          className={cx(s.splitSecondary, !secondary.label && s.splitSecondaryIcon)}
          aria-label={secondary.ariaLabel}
          title={secondary.title}
          disabled={disabled || secondary.disabled}
          aria-disabled={loading || undefined}
          onClick={event => {
            if (loading) {
              event.preventDefault()
              event.stopPropagation()
              return
            }
            secondary.onClick()
          }}
        >
          {secondary.icon}
          {secondary.label && <span>{secondary.label}</span>}
        </button>
      ) : menu ? (
        <Menu
          items={menu.items}
          align={menu.align ?? 'end'}
          side={menu.side ?? 'bottom'}
          trigger={
            <button
              type="button"
              className={cx(s.splitSecondary, s.splitSecondaryIcon)}
              aria-label={menu.ariaLabel}
              disabled={disabled}
              aria-disabled={loading || undefined}
            >
              <ChevronDown aria-hidden />
            </button>
          }
        />
      ) : null}
    </div>
  )
}

/* ==========================================================================
   GlassCapsule — LiquidGlass pill with optional magnetic sliding hover highlight
   ========================================================================== */
export interface GlassCapsuleProps {
  children: ReactNode
  className?: string
  role?: string
  'aria-label'?: string
  magnetic?: boolean
  style?: CSSProperties
}

export function GlassCapsule({
  children,
  className,
  role,
  'aria-label': ariaLabel,
  magnetic = true,
  style,
}: GlassCapsuleProps) {
  const rootRef = useRef<HTMLDivElement>(null)
  const wasVisibleRef = useRef(false)
  const [pill, setPill] = useState({ left: 0, width: 0, visible: false, animate: false })

  const hidePill = useCallback(() => {
    wasVisibleRef.current = false
    setPill(prev => (prev.visible ? { ...prev, visible: false } : prev))
  }, [])

  const trackTarget = useCallback((target: EventTarget | null) => {
    if (!magnetic) return
    const root = rootRef.current
    const el = target as HTMLElement | null
    if (!root || !el) return
    const item = el.closest<HTMLElement>('[data-capsule-item]')
    if (!item || !root.contains(item)) {
      hidePill()
      return
    }
    if (item.matches(':disabled, [aria-disabled="true"]')) {
      hidePill()
      return
    }
    const rootRect = root.getBoundingClientRect()
    const itemRect = item.getBoundingClientRect()
    const left = itemRect.width > 0 && rootRect.width > 0
      ? Math.round((itemRect.left - rootRect.left) * 2) / 2
      : item.offsetLeft
    const width = itemRect.width > 0
      ? Math.round(itemRect.width * 2) / 2
      : item.offsetWidth
    if (width <= 0) return
    const animate = wasVisibleRef.current
    wasVisibleRef.current = true
    setPill({ left, width, visible: true, animate })
  }, [hidePill, magnetic])

  const handlePointerOver = useCallback((event: PointerEvent<HTMLDivElement>) => {
    trackTarget(event.target)
  }, [trackTarget])

  const handleFocus = useCallback((event: FocusEvent<HTMLDivElement>) => {
    trackTarget(event.target)
  }, [trackTarget])

  const handleBlur = useCallback((event: FocusEvent<HTMLDivElement>) => {
    if (!rootRef.current?.contains(event.relatedTarget as Node | null)) {
      hidePill()
    }
  }, [hidePill])

  return (
    <div
      ref={rootRef}
      role={role}
      aria-label={ariaLabel}
      className={cx(s.capsule, className)}
      style={style}
      onPointerOver={magnetic ? handlePointerOver : undefined}
      onPointerLeave={magnetic ? hidePill : undefined}
      onFocus={magnetic ? handleFocus : undefined}
      onBlur={magnetic ? handleBlur : undefined}
    >
      {magnetic && (
        <span
          aria-hidden="true"
          className={s.capsuleHoverPill}
          data-visible={pill.visible || undefined}
          data-animate={pill.animate || undefined}
          style={{
            transform: `translate3d(${pill.left}px, 0, 0)`,
            width: `${pill.width}px`,
          }}
        />
      )}
      {children}
    </div>
  )
}

/* ==========================================================================
   ActionStrip — warm-paper fused status/info & action strip
   ========================================================================== */
export type ActionStripTone = 'ink' | 'evidence' | 'live' | 'danger'

export interface ActionStripProps {
  tone?: ActionStripTone
  icon?: ReactNode
  title: ReactNode
  detail?: ReactNode
  progress?: {
    percent: number | null
    label?: string
  }
  action?: ReactNode
  onClick?: () => void
  className?: string
  role?: string
  'aria-label'?: string
}

export function ActionStrip({
  tone = 'ink',
  icon,
  title,
  detail,
  progress,
  action,
  onClick,
  className,
  role,
  'aria-label': ariaLabel,
}: ActionStripProps) {
  const interactive = Boolean(onClick) && !action
  const clamped = progress && progress.percent !== null
    ? Math.max(0, Math.min(100, progress.percent))
    : null

  const body = (
    <>
      {icon && <span className={s.stripIcon} aria-hidden>{icon}</span>}
      <span className={s.stripBody}>
        <span className={s.stripTitle}>{title}</span>
        {detail && <span className={s.stripDetail}>{detail}</span>}
        {progress && (
          <span className={s.stripProgressRow}>
            <span
              className={s.stripProgressTrack}
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={clamped ?? undefined}
            >
              <span
                className={s.stripProgressFill}
                data-indeterminate={clamped === null || undefined}
                style={clamped !== null ? { transform: `scaleX(${clamped / 100})` } : undefined}
              />
            </span>
            {progress.label && <span className={s.stripProgressLabel}>{progress.label}</span>}
          </span>
        )}
      </span>
      {interactive ? (
        <ChevronRight className={s.stripArrow} aria-hidden />
      ) : action ? (
        <span className={s.stripAction}>{action}</span>
      ) : null}
    </>
  )

  if (interactive) {
    return (
      <button
        type="button"
        className={cx(s.strip, s.stripInteractive, className)}
        data-tone={tone}
        aria-label={ariaLabel}
        onClick={onClick}
      >
        {body}
      </button>
    )
  }

  return (
    <div
      className={cx(s.strip, className)}
      data-tone={tone}
      role={role ?? 'status'}
      aria-label={ariaLabel}
    >
      {body}
    </div>
  )
}

/* ==========================================================================
   ActionTile — tactile micro-workflow card button
   ========================================================================== */
export interface ActionTileProps {
  icon: ReactNode
  title: ReactNode
  description?: ReactNode
  onClick: () => void
  disabled?: boolean
  loading?: boolean
  className?: string
}

export function ActionTile({
  icon,
  title,
  description,
  onClick,
  disabled,
  loading,
  className,
}: ActionTileProps) {
  return (
    <button
      type="button"
      className={cx(s.tile, className)}
      disabled={disabled}
      aria-busy={loading || undefined}
      aria-disabled={loading || undefined}
      onClick={event => {
        if (loading) {
          event.preventDefault()
          event.stopPropagation()
          return
        }
        onClick()
      }}
    >
      <span className={s.tileIcon} aria-hidden>
        {loading ? <Spinner size={14} /> : icon}
      </span>
      <span className={s.tileBody}>
        <span className={s.tileTitle}>{title}</span>
        {description && <span className={s.tileDesc}>{description}</span>}
      </span>
      <ArrowUpRight className={s.tileArrow} aria-hidden />
    </button>
  )
}

/* ==========================================================================
   InlineEditableTitle — zero-shift click-to-edit serif heading
   ========================================================================== */
export interface InlineEditableTitleProps {
  value: string
  ariaLabel: string
  placeholder?: string
  disabled?: boolean
  className?: string
  onCommit: (next: string) => Promise<void> | void
}

export function InlineEditableTitle({
  value,
  ariaLabel,
  placeholder,
  disabled,
  className,
  onCommit,
}: InlineEditableTitleProps) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(value)
  const [saving, setSaving] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const skipBlurRef = useRef(false)
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    if (!editing) return
    const input = inputRef.current
    if (!input) return
    input.focus()
    input.select()
  }, [editing])

  const startEdit = () => {
    if (disabled || saving) return
    skipBlurRef.current = false
    setDraft(value)
    setEditing(true)
  }

  const cancel = () => {
    skipBlurRef.current = true
    setDraft(value)
    setEditing(false)
  }

  const commit = async () => {
    if (saving) return
    const trimmed = draft.trim()
    if (!trimmed || trimmed === value.trim()) {
      setDraft(value)
      setEditing(false)
      return
    }
    const result = onCommit(trimmed)
    if (result && typeof (result as Promise<void>).then === 'function') {
      setSaving(true)
      try {
        await result
      } finally {
        if (mountedRef.current) {
          setSaving(false)
          setEditing(false)
        }
      }
    } else {
      setEditing(false)
    }
  }

  return (
    <div className={cx(s.editableTitle, className)} data-editing={editing || undefined}>
      {editing ? (
        <input
          ref={inputRef}
          type="text"
          className={s.editableInput}
          value={draft}
          placeholder={placeholder}
          aria-label={ariaLabel}
          readOnly={saving}
          onChange={e => setDraft(e.target.value)}
          onKeyDown={e => {
            if (e.nativeEvent.isComposing) return
            if (e.key === 'Enter') {
              e.preventDefault()
              skipBlurRef.current = true
              void commit()
            } else if (e.key === 'Escape') {
              e.preventDefault()
              cancel()
            }
          }}
          onBlur={() => {
            if (skipBlurRef.current) {
              skipBlurRef.current = false
              return
            }
            void commit()
          }}
        />
      ) : (
        <button
          type="button"
          className={s.editableBtn}
          aria-label={ariaLabel}
          disabled={disabled}
          onClick={startEdit}
        >
          <span className={s.editableText} data-placeholder={!value || undefined}>
            {value || placeholder}
          </span>
          {!disabled && <Pencil className={s.editablePencil} aria-hidden />}
        </button>
      )}
    </div>
  )
}
