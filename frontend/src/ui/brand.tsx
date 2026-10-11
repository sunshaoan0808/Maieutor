/**
 * Maieutor mark: two page arcs meeting at a spine — an open book that also
 * reads as an "M". Drawn on a 16-unit grid so it stays crisp at 14–28px.
 */
import { useLocaleStore } from '../i18n'

export function BrandMark({ size = 16, title }: { size?: number; title?: string }) {
  return (
    <svg
      viewBox="0 0 16 16"
      width={size}
      height={size}
      fill="none"
      role={title ? 'img' : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
    >
      <path
        d="M2.5 12.6V5.3c0-.8.9-1.3 1.6-.9L8 6.7l3.9-2.3c.7-.4 1.6.1 1.6.9v7.3"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M8 6.7v6.1" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  )
}

/** Brand lockup: the name follows locale; login additionally shows the companion name. */
export function Wordmark({
  compact, tile = 26, variant = 'default',
}: {
  compact?: boolean
  tile?: number
  variant?: 'default' | 'lockup'
}) {
  const locale = useLocaleStore(st => st.locale)
  const chinese = locale !== 'en-US'
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
      <span
        aria-hidden
        style={{
          display: 'grid',
          placeItems: 'center',
          flex: 'none',
          width: tile,
          height: tile,
          borderRadius: Math.round(tile * 0.27),
          background: 'var(--mx-text)',
          color: 'var(--mx-canvas)',
        }}
      >
        <BrandMark size={Math.round(tile * 0.62)} />
      </span>
      {!compact && (
        <span style={{ display: 'inline-flex', flexDirection: 'column', minWidth: 0 }}>
          <span
            style={{
              fontSize: '0.9375rem',
              fontWeight: chinese ? 600 : 660,
              letterSpacing: chinese ? '0.06em' : '-0.02em',
              color: 'var(--mx-text)',
            }}
          >
            {chinese ? '启问' : 'Maieutor'}
          </span>
          {variant === 'lockup' && (
            <span style={{
              fontSize: '0.6875rem',
              letterSpacing: '0.12em',
              color: 'var(--mx-text-3)',
            }}>
              {chinese ? 'Maieutor' : String.fromCodePoint(0x542f, 0x95ee)}
            </span>
          )}
        </span>
      )}
    </span>
  )
}
