import { useMemo } from 'react'

export interface DnaSignatureVisualProps {
  seedText: string
  avoidCount: number
  blindSpotCount: number
  shiftCount: number
  distilling?: boolean
  dormant?: boolean
  className?: string
}

function hashString(input: string): number {
  let h = 2166136261
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return Math.abs(h)
}

/**
 * Deterministic generative SVG emblem representing the learner's cognitive DNA.
 * Twin archival strands + subtle dimensional nodes reflect real profile traits
 * without generic dashboard charts or synthetic neon glow.
 */
export function DnaSignatureVisual({
  seedText,
  avoidCount,
  blindSpotCount,
  shiftCount,
  distilling = false,
  dormant = false,
  className,
}: DnaSignatureVisualProps) {
  const geom = useMemo(() => {
    const h = hashString(seedText || 'maieutor-dna')
    const phase = ((h % 360) / 180) * Math.PI * 0.45
    const ampA = 25 + (h % 9)
    const ampB = 22 + ((h >> 4) % 8)
    const width = 280
    const centerY = 78
    const samples = 44

    const ptsA: Array<[number, number]> = []
    const ptsB: Array<[number, number]> = []

    for (let i = 0; i <= samples; i += 1) {
      const t = i / samples
      const x = 16 + t * (width - 32)
      const angle = t * Math.PI * 2.55 + phase
      const yA = centerY + Math.sin(angle) * ampA
      const yB = centerY + Math.sin(angle + Math.PI) * ampB
      ptsA.push([x, yA])
      ptsB.push([x, yB])
    }

    const toPath = (pts: Array<[number, number]>) =>
      pts
        .map(([x, y], idx) => `${idx === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`)
        .join(' ')

    const rungs = [4, 9, 14, 19, 24, 29, 34, 39].map((idx, i) => {
      const [x1, y1] = ptsA[idx]
      const [x2, y2] = ptsB[idx]
      let tone: 'ivory' | 'amber' | 'plum' = 'ivory'
      if (i % 3 === 1 && avoidCount > 0) tone = 'amber'
      else if (i % 3 === 2 && (shiftCount > 0 || blindSpotCount > 0)) tone = 'plum'
      return { x1, y1, x2, y2, tone, r: 2.3 + ((h >> i) % 2) * 0.7 }
    })

    // Subtle background orbital arcs for editorial specimen plate depth
    const orbitCx = 140 + ((h % 21) - 10)
    const orbitCy = 78 + (((h >> 5) % 13) - 6)

    return {
      pathA: toPath(ptsA),
      pathB: toPath(ptsB),
      rungs,
      orbitCx,
      orbitCy,
    }
  }, [seedText, avoidCount, blindSpotCount, shiftCount])

  const strokePrimary = dormant ? 'currentColor' : '#EEEAE2'
  const strokeSecondary = dormant ? 'currentColor' : '#E2AC55'
  const strokePlum = dormant ? 'currentColor' : '#C0A3DE'
  const pulseColor = '#E4553A'

  return (
    <svg
      viewBox="0 0 280 156"
      fill="none"
      role="img"
      aria-label="学习 DNA 认知图腾"
      className={className}
    >
      {/* Archival coordinate grid ticks & subtle orbital guide rings */}
      <circle
        cx={geom.orbitCx}
        cy={geom.orbitCy}
        r="58"
        stroke={strokePrimary}
        strokeOpacity={dormant ? 0.08 : 0.08}
        strokeWidth="0.75"
        strokeDasharray="2 4"
      />
      <circle
        cx={geom.orbitCx}
        cy={geom.orbitCy}
        r="92"
        stroke={strokePrimary}
        strokeOpacity={dormant ? 0.05 : 0.05}
        strokeWidth="0.75"
      />
      <line
        x1="14"
        y1="78"
        x2="266"
        y2="78"
        stroke={strokePrimary}
        strokeOpacity={dormant ? 0.08 : 0.08}
        strokeWidth="0.6"
      />

      {/* Connecting cognitive rungs */}
      {geom.rungs.map((rung, idx) => (
        <g key={idx}>
          <line
            x1={rung.x1.toFixed(1)}
            y1={rung.y1.toFixed(1)}
            x2={rung.x2.toFixed(1)}
            y2={rung.y2.toFixed(1)}
            stroke={strokePrimary}
            strokeOpacity={dormant ? 0.14 : 0.16}
            strokeWidth="0.75"
          />
          <circle
            cx={rung.x1.toFixed(1)}
            cy={rung.y1.toFixed(1)}
            r={rung.r}
            fill={
              rung.tone === 'amber'
                ? strokeSecondary
                : rung.tone === 'plum'
                  ? strokePlum
                  : strokePrimary
            }
            fillOpacity={dormant ? 0.35 : 0.92}
          />
          <circle
            cx={rung.x2.toFixed(1)}
            cy={rung.y2.toFixed(1)}
            r={rung.r * 0.78}
            fill={rung.tone === 'plum' ? strokePlum : strokePrimary}
            fillOpacity={dormant ? 0.22 : 0.56}
          />
        </g>
      ))}

      {/* Twin braided strands */}
      <path
        d={geom.pathA}
        stroke={distilling ? pulseColor : strokePrimary}
        strokeOpacity={dormant ? 0.28 : 0.86}
        strokeWidth="1.35"
        strokeLinecap="round"
      />
      <path
        d={geom.pathB}
        stroke={strokeSecondary}
        strokeOpacity={dormant ? 0.18 : 0.68}
        strokeWidth="1.15"
        strokeLinecap="round"
      />

      {/* Corner specimen crosshairs */}
      <g stroke={strokePrimary} strokeOpacity={dormant ? 0.14 : 0.22} strokeWidth="0.75">
        <path d="M12 18V12H18" />
        <path d="M268 18V12H262" />
        <path d="M12 138V144H18" />
        <path d="M268 138V144H262" />
      </g>
    </svg>
  )
}
