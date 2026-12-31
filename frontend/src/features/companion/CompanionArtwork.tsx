import { useId } from 'react'
import type { CoachOrbStyle } from '../../services/coachApi'
import { withAuthQuery } from '../../services/apiClient'
import s from './companion.module.css'

export type CompanionVisualState = 'idle' | 'thinking' | 'speaking'

function sealGlyph(name?: string | null): string {
  const clean = (name || '').trim()
  if (!clean) return '启'
  if (clean.includes('胡')) return '胡'
  if (clean.includes('蛊')) return '蛊'
  return Array.from(clean)[0] || '启'
}

function accentForStyle(style: CoachOrbStyle): { core: string; glow: string; rim: string } {
  switch (style) {
    case 'aurora':
      return { core: '#D4A8FF', glow: '#8B5CF6', rim: '#C4B5FD' }
    case 'amber':
      return { core: '#FFE2A8', glow: '#D9822B', rim: '#F2C572' }
    case 'mint':
      return { core: '#B6F2D4', glow: '#3D7A4A', rim: '#7CC99A' }
    case 'obsidian':
      return { core: '#E5E7EB', glow: '#64748B', rim: '#94A3B8' }
    default:
      return { core: '#FFF2D6', glow: '#C8412B', rim: '#E0AF4C' }
  }
}

export function CompanionArtwork({
  style,
  state = 'idle',
  avatarUrl,
  avatarFailed,
  onAvatarError,
  displayName,
  size = 'main',
}: {
  style: CoachOrbStyle
  state?: CompanionVisualState
  avatarUrl?: string | null
  avatarFailed?: boolean
  onAvatarError?: () => void
  displayName?: string | null
  size?: 'main' | 'mini' | 'preview'
}) {
  const uid = useId().replace(/:/g, '')
  const showCustom = Boolean(avatarUrl && !avatarFailed)
  const effectiveStyle: CoachOrbStyle = style === 'classic' ? 'lantern' : style
  const accent = accentForStyle(effectiveStyle)
  const isMini = size === 'mini'

  if (showCustom && avatarUrl) {
    const frameMode = effectiveStyle === 'freeform'
      ? 'freeform'
      : effectiveStyle === 'seal'
        ? 'seal'
        : 'medallion'
    return (
      <span
        className={s.customArt}
        data-frame={frameMode}
        data-state={state}
        data-size={size}
        aria-hidden
      >
        <img
          className={frameMode === 'freeform' ? s.customImgFreeform : s.customImgFramed}
          src={withAuthQuery(avatarUrl)}
          alt=""
          draggable={false}
          decoding="async"
          onError={onAvatarError}
        />
        {!isMini && state === 'thinking' && (
          <span className={frameMode === 'seal' ? s.thinkSquareRing : s.thinkHalo} />
        )}
      </span>
    )
  }

  /* 1. 无框自由立绘 · 《蛊真人》大胡子前辈（非球形！） */
  if (effectiveStyle === 'bearded_elder') {
    return (
      <span className={s.artWrap} data-kind="bearded_elder" data-state={state} data-size={size} aria-hidden>
        <svg viewBox="0 0 88 92" fill="none" className={s.artSvg}>
          <defs>
            <linearGradient id={`${uid}-hat`} x1="10" y1="18" x2="78" y2="38" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#DFBA7E" />
              <stop offset="52%" stopColor="#A67E47" />
              <stop offset="100%" stopColor="#5E4322" />
            </linearGradient>
            <linearGradient id={`${uid}-skin`} x1="44" y1="30" x2="44" y2="58" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#E9C79E" />
              <stop offset="100%" stopColor="#C4956A" />
            </linearGradient>
            <linearGradient id={`${uid}-beard`} x1="44" y1="45" x2="44" y2="75" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#352E28" />
              <stop offset="100%" stopColor="#181512" />
            </linearGradient>
            <linearGradient id={`${uid}-cloak`} x1="44" y1="54" x2="44" y2="85" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#463B31" />
              <stop offset="100%" stopColor="#231E1A" />
            </linearGradient>
            <radialGradient id={`${uid}-fire`} cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="#FFF4D1" />
              <stop offset="45%" stopColor="#E8A94A" stopOpacity="0.85" />
              <stop offset="100%" stopColor="#C8412B" stopOpacity="0" />
            </radialGradient>
          </defs>

          {/* Soft grounded shadow on warm paper */}
          {!isMini && <ellipse cx="44" cy="85" rx="22" ry="4" fill="rgba(23,22,20,0.16)" />}

          {/* Thinking subtle golden aura arc behind figure */}
          {!isMini && state === 'thinking' && (
            <path
              className={s.elderOrbit}
              d="M17 48A28 28 0 0 1 71 42"
              stroke="#D99B38"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeDasharray="16 10"
            />
          )}

          <g className={s.elderFigure}>
            {/* Southern border warm firefly beside the elder */}
            <g className={s.fireflyFloat}>
              <circle cx="72" cy="48" r="8.5" fill={`url(#${uid}-fire)`} />
              <circle cx="72" cy="48" r="2.2" fill="#FFF8E3" />
            </g>
            {!isMini && (
              <circle className={s.fireflyFloatAlt} cx="16" cy="44" r="1.7" fill="#E8B968" />
            )}

            {/* Caravan cloak / shoulders (free silhouette, no circle frame) */}
            <path
              d="M20 81C21.5 64 30 57 44 57C58 57 66.5 64 68 81C61 84.2 52.5 85.2 44 85.2C35.5 85.2 27 84.2 20 81Z"
              fill={`url(#${uid}-cloak)`}
            />
            <path
              d="M31 60L44 74L57 60"
              stroke="#9D7648"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              opacity="0.72"
            />
            <path
              d="M25 69C31 67 57 67 63 69"
              stroke="#C8412B"
              strokeWidth="1.6"
              strokeLinecap="round"
              opacity="0.58"
            />

            {/* Head */}
            <ellipse cx="44" cy="44" rx="14.2" ry="15.2" fill={`url(#${uid}-skin)`} />

            {/* Weathered steady brows & blinking eyes */}
            <path d="M33.2 38.4C35.5 36.8 38.4 36.8 40.3 38" stroke="#261F19" strokeWidth="2.1" strokeLinecap="round" />
            <path d="M47.7 38C49.6 36.8 52.5 36.8 54.8 38.4" stroke="#261F19" strokeWidth="2.1" strokeLinecap="round" />
            <g className={s.eyeBlink}>
              <ellipse cx="37.2" cy="42.4" rx="2.1" ry="2.4" fill="#1B1714" />
              <circle cx="37.9" cy="41.5" r="0.75" fill="#FAF0DC" />
              <ellipse cx="50.8" cy="42.4" rx="2.1" ry="2.4" fill="#1B1714" />
              <circle cx="51.5" cy="41.5" r="0.75" fill="#FAF0DC" />
            </g>

            {/* Nose ridge */}
            <path d="M44 41.5V46.8" stroke="#9F704A" strokeWidth="1.4" strokeLinecap="round" />

            {/* Full textured beard (silhouette extends cleanly over collar) */}
            <path
              d="M29.2 46.2C29 56.8 34.5 67.5 44 69.8C53.5 67.5 59 56.8 58.8 46.2C56 48.4 52.8 49.8 50.2 49.5C48.2 48 46.2 47.4 44 47.4C41.8 47.4 39.8 48 37.8 49.5C35.2 49.8 32 48.4 29.2 46.2Z"
              fill={`url(#${uid}-beard)`}
            />
            <path
              d="M35.2 48.8C38 46.8 41.4 46.8 44 48.4C46.6 46.8 50 46.8 52.8 48.8C50.8 51.6 47.4 52 44 50.6C40.6 52 37.2 51.6 35.2 48.8Z"
              fill="#3F362E"
            />
            {/* Calm knowing smile */}
            <path d="M40.6 53.2C42.5 54.6 45.5 54.6 47.4 53.2" stroke="#D9B08A" strokeWidth="1.45" strokeLinecap="round" />
            {/* Silver frost streaks in beard */}
            <path d="M36.5 57.5L38.6 63M51.5 57.5L49.4 63M44 59.5V65.5" stroke="#8C8277" strokeWidth="1.15" strokeLinecap="round" opacity="0.58" />

            {/* Iconic wide-brim bamboo conical hat (斗笠) */}
            <path
              d="M8 34.2C21 27.2 33.5 22.8 44 14.5C54.5 22.8 67 27.2 80 34.2C64.5 38.2 23.5 38.2 8 34.2Z"
              fill={`url(#${uid}-hat)`}
              stroke="#4A341B"
              strokeWidth="1.1"
              strokeLinejoin="round"
            />
            {/* Woven bamboo rib details */}
            <path d="M13 34.2C28 31.6 60 31.6 75 34.2" stroke="#F6E3BC" strokeWidth="1.15" opacity="0.58" />
            <path d="M27 28.2C36 25.8 52 25.8 61 28.2" stroke="#4D371C" strokeWidth="1.15" opacity="0.52" />
            {/* Vermilion band & trailing knot */}
            <path d="M31.5 35.2C38.5 37 49.5 37 56.5 35.2" stroke="#C8412B" strokeWidth="2.4" strokeLinecap="round" />
            <path d="M56 35.4C58.8 38.5 60 41.5 59.4 45" stroke="#C8412B" strokeWidth="1.8" strokeLinecap="round" />
          </g>
        </svg>
      </span>
    )
  }

  /* 2. 悬空书斋风灯 · 暖纸提灯（非球形，全站新默认！） */
  if (effectiveStyle === 'lantern') {
    return (
      <span className={s.artWrap} data-kind="lantern" data-state={state} data-size={size} aria-hidden>
        <svg viewBox="0 0 80 90" fill="none" className={s.artSvg}>
          <defs>
            <radialGradient id={`${uid}-glow`} cx="50%" cy="48%" r="50%">
              <stop offset="0%" stopColor="#FFF7DE" stopOpacity="0.96" />
              <stop offset="48%" stopColor="#F2B857" stopOpacity="0.45" />
              <stop offset="100%" stopColor="#C8412B" stopOpacity="0" />
            </radialGradient>
            <linearGradient id={`${uid}-paper`} x1="40" y1="22" x2="40" y2="66" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#FFFDF7" />
              <stop offset="55%" stopColor="#F8ECDA" />
              <stop offset="100%" stopColor="#EBD6B7" />
            </linearGradient>
            <radialGradient id={`${uid}-flame`} cx="50%" cy="62%" r="54%">
              <stop offset="0%" stopColor="#FFFDF5" />
              <stop offset="55%" stopColor="#F4B649" />
              <stop offset="100%" stopColor="#C8412B" />
            </radialGradient>
          </defs>

          {!isMini && <ellipse cx="40" cy="84" rx="16" ry="3.2" fill="rgba(23,22,20,0.14)" />}

          {/* Warm ambient halo radiating through rice paper */}
          <circle className={s.lanternHalo} cx="40" cy="45" r="32" fill={`url(#${uid}-glow)`} />

          <g className={s.lanternSwing}>
            {/* Top ring & handle */}
            <circle cx="40" cy="11" r="3.6" stroke="#2B2621" strokeWidth="2.1" />
            <path d="M40 14.5V19" stroke="#2B2621" strokeWidth="2.1" strokeLinecap="round" />

            {/* Upper wooden cap (hexagonal eaves) */}
            <path d="M24 23.5L31 18.5H49L56 23.5H24Z" fill="#231F1B" />
            <rect x="27" y="23" width="26" height="2.4" rx="1.2" fill="#8E683C" />

            {/* Translucent warm paper hexagonal lantern body */}
            <path
              d="M26 25.5H54L59 44.5L53 64H27L21 44.5L26 25.5Z"
              fill={`url(#${uid}-paper)`}
              stroke="#27221E"
              strokeWidth="2.1"
              strokeLinejoin="round"
            />
            {/* Delicate lattice ribs */}
            <path d="M32 25.5L29 44.5L32.5 64" stroke="#27221E" strokeWidth="1.25" opacity="0.28" />
            <path d="M48 25.5L51 44.5L47.5 64" stroke="#27221E" strokeWidth="1.25" opacity="0.28" />
            <path d="M22.5 44.5H57.5" stroke="#27221E" strokeWidth="1" opacity="0.16" />

            {/* Inner breathing candle flame */}
            <g className={s.flameFlicker}>
              <path
                d="M40 33.5C43.8 39 46.2 43.2 46.2 46.8C46.2 50.4 43.4 53 40 53C36.6 53 33.8 50.4 33.8 46.8C33.8 43.2 36.2 39 40 33.5Z"
                fill={`url(#${uid}-flame)`}
              />
              <ellipse cx="40" cy="47.8" rx="2.4" ry="3.4" fill="#FFFDF6" />
            </g>

            {/* Lower wooden base */}
            <path d="M26 64H54L49.5 68.5H30.5L26 64Z" fill="#231F1B" />

            {/* Vermilion silk tassel swaying beneath */}
            <g className={s.tasselSway}>
              <circle cx="40" cy="70.8" r="2.2" fill="#C8412B" />
              <path d="M40 73V81.5" stroke="#C8412B" strokeWidth="2.6" strokeLinecap="round" />
              <path d="M38.2 74.5L37.4 80.5M41.8 74.5L42.6 80.5" stroke="#A62F1D" strokeWidth="1.15" strokeLinecap="round" />
            </g>
          </g>
        </svg>
      </span>
    )
  }

  /* 3. 东方方印 · 圆角石章（非球形！） */
  if (effectiveStyle === 'seal') {
    const glyph = sealGlyph(displayName)
    return (
      <span className={s.artWrap} data-kind="seal" data-state={state} data-size={size} aria-hidden>
        <span className={s.sealStamp}>
          <span className={s.sealInner}>
            <span className={s.sealChar}>{glyph}</span>
          </span>
          {!isMini && state === 'thinking' && <span className={s.thinkSquareRing} />}
        </span>
      </span>
    )
  }

  /* 4. 墨玉凝珠 · 逆流星火（精致东方玻璃珠，替代旧蓝紫塑料球） */
  return (
    <span className={s.artWrap} data-kind="ember_jade" data-state={state} data-size={size} aria-hidden>
      <span className={s.jadeSphere} style={{ '--jade-glow': accent.glow, '--jade-rim': accent.rim } as React.CSSProperties}>
        <svg viewBox="0 0 80 80" fill="none" className={s.artSvg}>
          <defs>
            <radialGradient id={`${uid}-core`} cx="50%" cy="46%" r="50%">
              <stop offset="0%" stopColor={accent.core} />
              <stop offset="42%" stopColor={accent.rim} />
              <stop offset="76%" stopColor={accent.glow} stopOpacity="0.65" />
              <stop offset="100%" stopColor={accent.glow} stopOpacity="0" />
            </radialGradient>
            <linearGradient id={`${uid}-arc`} x1="14" y1="16" x2="66" y2="66" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor={accent.rim} stopOpacity="0.95" />
              <stop offset="55%" stopColor={accent.glow} stopOpacity="0.45" />
              <stop offset="100%" stopColor={accent.rim} stopOpacity="0" />
            </linearGradient>
          </defs>
          <path d="M18 26C23 16 34 12 46 14" stroke="rgba(255,250,240,0.42)" strokeWidth="2.1" strokeLinecap="round" />
          <g className={s.jadeSwirl}>
            <path d="M17 44C17 27 31 17 46 20C59 22.8 65 36 60 50" stroke={`url(#${uid}-arc)`} strokeWidth="2.3" strokeLinecap="round" />
            <path d="M62 37C60 54 46 64 31 59.5C21 56.5 16.5 47 18.5 38" stroke={accent.rim} strokeOpacity="0.34" strokeWidth="1.5" strokeLinecap="round" />
            <circle cx="57" cy="25" r="2" fill={accent.core} />
          </g>
          <g className={s.jadeSpark}>
            <circle cx="40" cy="40" r="22" fill={`url(#${uid}-core)`} />
            <path d="M40 25C43 32.5 47.5 37 55 40C47.5 43 43 47.5 40 55C37 47.5 32.5 43 25 40C32.5 37 37 32.5 40 25Z" fill="#FFF7E6" />
            <circle cx="40" cy="40" r="4" fill="#FFFFFF" />
          </g>
        </svg>
        {!isMini && state === 'thinking' && <span className={s.thinkHalo} />}
      </span>
    </span>
  )
}
