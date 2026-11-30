/**
 * Maieutor mark: two G1-continuous open-book folio arcs meeting at a spine
 * (reading as an "M"), crowned by a subtle spark of inquiry ("启问").
 * Drawn on a 20-unit optical grid so curves stay razor-crisp from 14px to 48px.
 */
import { tr, useLocaleStore } from '../i18n'
import s from './brand.module.css'

export function BrandMark({
  size = 18,
  title,
  live,
  squeeze,
  spark = true,
  sparkTone = 'ink',
  className,
}: {
  size?: number
  title?: string
  live?: boolean
  squeeze?: boolean
  spark?: boolean
  sparkTone?: 'ink' | 'live'
  className?: string
}) {
  return (
    <svg
      viewBox="0 0 20 20"
      width={size}
      height={size}
      fill="none"
      className={className ? `${s.mark} ${className}` : s.mark}
      data-live={live || undefined}
      role={title ? 'img' : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
    >
      <g className={s.body} data-squeeze={squeeze || undefined}>
        <path
          className={s.leftPage}
          d="M3.4 15.75V7.9C3.4 6.65 4.55 5.97 5.65 6.5C7.15 7.22 8.85 8.2 10 9.8"
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          className={s.rightPage}
          d="M16.6 15.75V7.9C16.6 6.65 15.45 5.97 14.35 6.5C12.85 7.22 11.15 8.2 10 9.8"
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          className={s.spine}
          d="M10 9.8V16.2"
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinecap="round"
        />
        {spark && (
          <circle
            className={s.spark}
            data-tone={sparkTone}
            cx="10"
            cy="4.75"
            r="1.25"
          />
        )}
      </g>
    </svg>
  )
}

/** Mark set on a sculpted inkstone squircle tile + editorial wordmark. */
export function Wordmark({
  compact,
  tile = 26,
  variant,
  live,
}: {
  compact?: boolean
  tile?: number
  variant?: 'lockup' | 'sidebar'
  live?: boolean
}) {
  const en = useLocaleStore(st => st.locale) === 'en-US'
  return (
    <span className={s.wordmark} data-variant={variant} data-compact={compact || undefined}>
      <span
        aria-hidden
        className={s.tile}
        style={{
          width: tile,
          height: tile,
          borderRadius: Math.round(tile * 0.285),
        }}
      >
        <BrandMark size={Math.round(tile * 0.68)} live={live} spark sparkTone="live" />
      </span>
      {!compact && (
        <span className={s.wordText}>
          <span className={s.wordTitle} data-en={en || undefined}>
            {tr('启问')}
          </span>
          {(variant === 'lockup' || variant === 'sidebar') && (
            <span className={s.wordSub} data-variant={variant}>
              {en ? '启问' : 'Maieutor'}
            </span>
          )}
        </span>
      )}
    </span>
  )
}
