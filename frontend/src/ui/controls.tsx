import {
  forwardRef,
  useEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type CSSProperties,
  type HTMLAttributes,
  type ReactNode,
} from 'react'
import * as RTooltip from '@radix-ui/react-tooltip'
import s from './controls.module.css'

export const cx = (...c: Array<string | false | null | undefined>) => c.filter(Boolean).join(' ')

/* ---------- Spinner ---------- */
export function Spinner({ size = 16, className }: { size?: number; className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      className={cx(s.spinner, className)}
      data-mx-motion="essential"
      aria-hidden
    >
      <circle className={s.spinnerTrack} cx="12" cy="12" r="9" strokeWidth="2.4" />
      <circle className={s.spinnerArc} cx="12" cy="12" r="9" strokeWidth="2.4" />
    </svg>
  )
}

function ConfirmCheckGlyph({ size = 15 }: { size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} className={s.confirmGlyph} aria-hidden>
      <path d="M5 13l4.2 4.2L19 7.5" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

/* ---------- Button ---------- */
export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'soft' | 'evidence' | 'danger' | 'dangerSolid' | 'hero' | 'editorial'
export type ButtonSize = 'sm' | 'md' | 'lg'
export type ButtonStatus = 'idle' | 'pending' | 'loading' | 'confirmed' | 'error'

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
  accent?: 'live'
  icon?: ReactNode
  iconRight?: ReactNode
  loading?: boolean
  status?: ButtonStatus
  loadingMode?: 'auto' | 'icon-slot' | 'replace'
  block?: boolean
}

const LOADING_GRACE_MS = 180

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = 'secondary',
    size = 'md',
    accent,
    icon,
    iconRight,
    loading,
    status,
    loadingMode = 'auto',
    block,
    className,
    children,
    type = 'button',
    disabled,
    onClick,
    ...rest
  },
  ref,
) {
  const isBusy = Boolean(loading || status === 'pending' || status === 'loading')
  const [spinnerReady, setSpinnerReady] = useState(() => status === 'loading')
  const [nudge, setNudge] = useState(false)
  const nudgeTimer = useRef<number | null>(null)

  useEffect(() => {
    if (status === 'loading') {
      setSpinnerReady(true)
      return
    }
    if (!isBusy) {
      setSpinnerReady(false)
      return
    }
    const timer = window.setTimeout(() => setSpinnerReady(true), LOADING_GRACE_MS)
    return () => window.clearTimeout(timer)
  }, [isBusy, status])

  useEffect(() => () => {
    if (nudgeTimer.current !== null) window.clearTimeout(nudgeTimer.current)
  }, [])

  const phase: ButtonStatus = status
    ? status === 'pending' && spinnerReady
      ? 'loading'
      : status
    : isBusy
      ? spinnerReady
        ? 'loading'
        : 'pending'
      : 'idle'

  const useIconSlot = (loadingMode === 'icon-slot' || (loadingMode === 'auto' && Boolean(icon))) && Boolean(children)
  const glyphSize = size === 'sm' ? 13 : size === 'lg' ? 16 : 15
  const showOverlaySpinner = !useIconSlot && phase === 'loading'
  const showOverlayDone = !useIconSlot && phase === 'confirmed'

  return (
    <button
      ref={ref}
      type={type}
      className={cx(s.btn, s[variant], size !== 'md' && s[size], block && s.block, className)}
      disabled={disabled}
      {...rest}
      data-phase={phase !== 'idle' ? phase : undefined}
      data-icon-slot={useIconSlot || undefined}
      data-nudge={nudge || undefined}
      aria-busy={isBusy || rest['aria-busy']}
      aria-disabled={isBusy || rest['aria-disabled']}
      onClick={event => {
        if (isBusy || rest['aria-disabled'] === true || rest['aria-disabled'] === 'true') {
          // Keep focus while busy, cancel native submit activation, and give a subtle busy nudge.
          event.preventDefault()
          event.stopPropagation()
          if (isBusy) {
            setNudge(true)
            if (nudgeTimer.current !== null) window.clearTimeout(nudgeTimer.current)
            nudgeTimer.current = window.setTimeout(() => setNudge(false), 140)
          }
          return
        }
        onClick?.(event)
      }}
    >
      <span className={s.btnLabel}>
        {accent === 'live' && <span className={s.btnAccentDot} aria-hidden />}
        {useIconSlot ? (
          <span className={s.btnIconSlot} data-slot-state={phase} aria-hidden>
            <span className={s.slotIdle}>{icon}</span>
            <span className={s.slotSpin}>
              <Spinner size={glyphSize} />
            </span>
            <span className={s.slotDone}>
              <ConfirmCheckGlyph size={glyphSize} />
            </span>
          </span>
        ) : (
          icon
        )}
        {children}
        {iconRight}
      </span>
      {showOverlaySpinner && (
        <span className={s.btnSpinner}>
          <Spinner size={glyphSize} />
        </span>
      )}
      {showOverlayDone && (
        <span className={s.btnDone} aria-hidden>
          <ConfirmCheckGlyph size={glyphSize} />
        </span>
      )}
    </button>
  )
})

/* ---------- Tooltip ---------- */
export function Tooltip({
  label,
  kbd,
  side = 'top',
  children,
  disabled,
  hoverOnly = false,
}: {
  label: ReactNode
  kbd?: string[]
  side?: 'top' | 'right' | 'bottom' | 'left'
  children: ReactNode
  disabled?: boolean
  hoverOnly?: boolean
}) {
  if (disabled) return <>{children}</>
  return (
    <RTooltip.Root>
      <RTooltip.Trigger asChild>{children}</RTooltip.Trigger>
      <RTooltip.Portal>
        <RTooltip.Content
          side={side}
          sideOffset={6}
          collisionPadding={8}
          data-hover-only={hoverOnly ? 'true' : undefined}
          className={s.tooltip}
        >
          {label}
          {kbd && (
            <span style={{ display: 'inline-flex', gap: 3 }}>
              {kbd.map(k => (
                <Kbd key={k}>{k}</Kbd>
              ))}
            </span>
          )}
        </RTooltip.Content>
      </RTooltip.Portal>
    </RTooltip.Root>
  )
}

export const TooltipProvider = ({ children }: { children: ReactNode }) => (
  <RTooltip.Provider delayDuration={380} skipDelayDuration={220}>
    {children}
  </RTooltip.Provider>
)

/* ---------- IconButton ---------- */
export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  label: string
  kbd?: string[]
  active?: boolean
  size?: 'sm' | 'md'
  tooltipSide?: 'top' | 'right' | 'bottom' | 'left'
  noTooltip?: boolean
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, kbd, active, size = 'md', tooltipSide, noTooltip, className, children, type = 'button', ...rest },
  ref,
) {
  const button = (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      data-active={active || undefined}
      className={cx(s.iconBtn, size === 'sm' && s.iconBtnSm, className)}
      {...rest}
    >
      {children}
    </button>
  )
  if (noTooltip) return button
  return (
    <Tooltip label={label} kbd={kbd} side={tooltipSide} hoverOnly>
      {button}
    </Tooltip>
  )
})

/* ---------- Kbd ---------- */
export const Kbd = ({ children }: { children: ReactNode }) => <kbd className={s.kbd}>{children}</kbd>

/* ---------- Badge ---------- */
export type Tone = 'neutral' | 'ink' | 'evidence' | 'success' | 'warning' | 'danger'

export function Badge({
  children,
  icon,
  tone = 'neutral',
  variant = 'soft',
  className,
  ...rest
}: HTMLAttributes<HTMLSpanElement> & { icon?: ReactNode; tone?: Tone; variant?: 'soft' | 'outline' }) {
  return (
    <span className={cx(s.badge, className)} data-tone={tone} data-variant={variant} {...rest}>
      {icon}
      {children}
    </span>
  )
}

/* ---------- Chip (toggleable filter pill) ---------- */
export function Chip({
  children,
  icon,
  selected,
  onClick,
  className,
}: {
  children: ReactNode
  icon?: ReactNode
  selected?: boolean
  onClick?: () => void
  className?: string
}) {
  if (!onClick) {
    return (
      <span className={cx(s.chip, className)} data-selected={selected || undefined}>
        {icon}
        {children}
      </span>
    )
  }
  return (
    <button type="button" className={cx(s.chip, className)} aria-pressed={!!selected} onClick={onClick}>
      {icon}
      {children}
    </button>
  )
}

/* ---------- Citation ---------- */
export function Cite({
  n,
  active,
  onClick,
  label,
}: {
  n: number | string
  active?: boolean
  onClick?: () => void
  label?: string
}) {
  return (
    <button
      type="button"
      className={s.cite}
      data-active={active || undefined}
      onClick={onClick}
      aria-label={label ?? `查看来源 ${n}`}
    >
      {n}
    </button>
  )
}

/* ---------- Highlight (animated highlighter stroke) ---------- */
export function Highlight({ children, lit = true }: { children: ReactNode; lit?: boolean }) {
  const [on, setOn] = useState(false)
  useEffect(() => {
    if (!lit) {
      setOn(false)
      return
    }
    const id = requestAnimationFrame(() => setOn(true))
    return () => cancelAnimationFrame(id)
  }, [lit])
  return (
    <mark className={s.mark} data-lit={on || undefined}>
      {children}
    </mark>
  )
}

/* ---------- ProgressRing ---------- */
export function ProgressRing({
  value,
  size = 44,
  stroke = 4,
  color,
  children,
  label,
}: {
  value: number
  size?: number
  stroke?: number
  color?: string
  children?: ReactNode
  label?: string
}) {
  const r = (size - stroke) / 2
  const c = 2 * Math.PI * r
  const [shown, setShown] = useState(0)
  useEffect(() => {
    const id = requestAnimationFrame(() => setShown(value))
    return () => cancelAnimationFrame(id)
  }, [value])
  const clamped = Math.min(Math.max(shown, 0), 1)
  return (
    <div
      role={label ? 'img' : undefined}
      aria-label={label}
      style={{ position: 'relative', width: size, height: size, flex: 'none', color: color ?? 'var(--mx-ink)' }}
    >
      <svg width={size} height={size} className={s.ring} data-active={clamped > 0 || undefined} aria-hidden>
        <circle className={s.ringTrack} cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} />
        <circle
          className={s.ringValue}
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - clamped)}
        />
      </svg>
      {children && (
        <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center' }}>{children}</div>
      )}
    </div>
  )
}

/* ---------- ProgressBar ---------- */
export function ProgressBar({
  value = 0,
  indeterminate = false,
  streaming = false,
  color,
  label,
  className,
}: {
  value?: number
  indeterminate?: boolean
  streaming?: boolean
  color?: string
  label?: string
  className?: string
}) {
  const [shown, setShown] = useState(0)
  useEffect(() => {
    if (indeterminate) return
    const id = requestAnimationFrame(() => setShown(value))
    return () => cancelAnimationFrame(id)
  }, [indeterminate, value])
  const pct = Math.min(Math.max(shown, 0), 1)
  const active = streaming && !indeterminate && value > 0 && value < 1
  return (
    <div
      className={cx(s.bar, className)}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={indeterminate ? undefined : Math.round(Math.min(Math.max(value, 0), 1) * 100)}
      data-indeterminate={indeterminate || undefined}
      data-active={active || undefined}
    >
      <div
        className={s.barFill}
        style={
          indeterminate
            ? ({ ['--bar-color' as string]: color } as CSSProperties)
            : ({ transform: `scaleX(${pct})`, ['--bar-color' as string]: color } as CSSProperties)
        }
      />
    </div>
  )
}

/* ---------- Mastery pips (1–5) ---------- */
export function MasteryPips({ level, max = 5 }: { level: number; max?: number }) {
  const l = Math.max(0, Math.min(max, Math.round(level)))
  const style = { '--pip-color': `var(--mx-m${Math.max(1, l)})` } as CSSProperties
  return (
    <span className={s.pips} style={style} role="img" aria-label={`掌握度 ${l}/${max}`}>
      {Array.from({ length: max }, (_, i) => (
        <span key={i} data-on={i < l} />
      ))}
    </span>
  )
}

/* ---------- CountUp ---------- */
export function CountUp({
  value,
  duration = 800,
  format = (n: number) => String(Math.round(n)),
}: {
  value: number
  duration?: number
  format?: (n: number) => string
}) {
  const [n, setN] = useState(value)
  const from = useRef(0)
  useEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      setN(value)
      from.current = value
      return
    }
    let raf = 0
    const start = performance.now()
    const origin = from.current
    const tick = (t: number) => {
      const p = Math.min((t - start) / duration, 1)
      const eased = 1 - Math.pow(1 - p, 4)
      setN(origin + (value - origin) * eased)
      if (p < 1) raf = requestAnimationFrame(tick)
      else from.current = value
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [value, duration])
  return <span className="mx-num">{format(n)}</span>
}

/* ---------- Skeleton ---------- */
export function Skeleton({
  width = '100%',
  height = 14,
  radius,
  className,
  style,
}: {
  width?: number | string
  height?: number | string
  radius?: number
  className?: string
  style?: CSSProperties
}) {
  return (
    <span
      aria-hidden
      className={cx(s.skeleton, className)}
      style={{ width, height, borderRadius: radius, ...style }}
    />
  )
}

/* ---------- Separator ---------- */
export function Separator({ orientation = 'horizontal', className }: { orientation?: 'horizontal' | 'vertical'; className?: string }) {
  return <span role="separator" aria-orientation={orientation} data-orientation={orientation} className={cx(s.separator, className)} />
}
