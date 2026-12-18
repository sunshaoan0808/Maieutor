import {
  forwardRef,
  useLayoutEffect,
  useRef,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from 'react'
import { CircleAlert } from 'lucide-react'
import { cx } from './controls'
import s from './forms.module.css'

/* ---------- Field (label + hint + error wiring) ---------- */
export function Field({
  label,
  hint,
  error,
  optional,
  htmlFor,
  aside,
  children,
  className,
}: {
  label?: ReactNode
  hint?: ReactNode
  error?: ReactNode
  optional?: boolean
  htmlFor?: string
  aside?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <div className={cx(s.field, className)}>
      {(label || aside) && (
        <div className={s.fieldLabelRow}>
          {label && (
            <label className={s.label} htmlFor={htmlFor}>
              {label}
              {optional && <span className={s.optional}>可选</span>}
            </label>
          )}
          {aside}
        </div>
      )}
      {children}
      {error ? (
        <span className={s.error} role="alert">
          <CircleAlert aria-hidden />
          {error}
        </span>
      ) : hint ? (
        <span className={s.hint}>{hint}</span>
      ) : null}
    </div>
  )
}

/* ---------- Input ---------- */
export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'size' | 'prefix'> {
  size?: 'sm' | 'md' | 'lg'
  prefix?: ReactNode
  suffix?: ReactNode
  invalid?: boolean
  wrapperClassName?: string
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { size = 'md', prefix, suffix, invalid, disabled, className, wrapperClassName, ...rest },
  ref,
) {
  return (
    <div
      className={cx(s.control, wrapperClassName)}
      data-size={size}
      data-invalid={invalid || undefined}
      data-disabled={disabled || undefined}
    >
      {prefix && <span className={s.affix}>{prefix}</span>}
      <input
        ref={ref}
        className={cx(s.input, className)}
        disabled={disabled}
        aria-invalid={invalid || undefined}
        {...rest}
      />
      {suffix && <span className={s.affix}>{suffix}</span>}
    </div>
  )
})

/* ---------- Textarea (optionally auto-growing) ---------- */
export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  invalid?: boolean
  autoGrow?: boolean
  maxHeight?: number
  reading?: boolean
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { invalid, autoGrow, maxHeight = 320, reading, className, value, style, ...rest },
  ref,
) {
  const inner = useRef<HTMLTextAreaElement | null>(null)
  useLayoutEffect(() => {
    if (!autoGrow || !inner.current) return
    const el = inner.current
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight + 2, maxHeight)}px`
  }, [autoGrow, maxHeight, value])
  return (
    <textarea
      ref={node => {
        inner.current = node
        if (typeof ref === 'function') ref(node)
        else if (ref) ref.current = node
      }}
      className={cx(s.textarea, className)}
      data-invalid={invalid || undefined}
      data-reading={reading || undefined}
      aria-invalid={invalid || undefined}
      value={value}
      style={autoGrow ? { resize: 'none', overflowY: 'auto', ...style } : style}
      {...rest}
    />
  )
})
