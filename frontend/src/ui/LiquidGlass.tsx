import { useId, useMemo } from 'react'

interface GlassMapResult {
  dataUrl: string
  scale: number
  maxOffset: number
}

const MAX_CACHE = 16
const mapCache = new Map<string, GlassMapResult>()

let svgBackdropSupport: boolean | null = null

export function supportsSvgBackdropRefraction(): boolean {
  if (svgBackdropSupport !== null) return svgBackdropSupport
  if (typeof window === 'undefined' || typeof navigator === 'undefined' || typeof CSS === 'undefined') {
    svgBackdropSupport = false
    return false
  }
  const ua = navigator.userAgent || ''
  const isTouchMac = /Macintosh/.test(ua) && navigator.maxTouchPoints > 1
  const isSafari = /iPhone|iPad|iPod/.test(ua) || isTouchMac || (/AppleWebKit/.test(ua) && !/Chrome|Chromium|Edg|OPR|Android/.test(ua))
  const isFirefox = /Firefox\//.test(ua)
  const hasBackdrop =
    CSS.supports('backdrop-filter', 'blur(1px)') || CSS.supports('-webkit-backdrop-filter', 'blur(1px)')
  svgBackdropSupport = hasBackdrop && !isSafari && !isFirefox
  return svgBackdropSupport
}

function smoothstep(edge0: number, edge1: number, x: number): number {
  const t = Math.max(0, Math.min(1, (x - edge0) / (edge1 - edge0)))
  return t * t * (3 - 2 * t)
}

function roundedBoxSdf(px: number, py: number, cx: number, cy: number, hx: number, hy: number, r: number): number {
  const qx = Math.abs(px - cx) - hx
  const qy = Math.abs(py - cy) - hy
  return Math.hypot(Math.max(qx, 0), Math.max(qy, 0)) + Math.min(Math.max(qx, qy), 0) - r
}

export function buildGlassDisplacementMap(
  width: number,
  height: number,
  radius: number,
  options: { bezel?: number; depth?: number } = {},
): GlassMapResult | null {
  if (typeof document === 'undefined') return null
  const bezel = options.bezel ?? Math.min(width, height) * 0.34
  const depth = options.depth ?? 10
  const key = `${width}x${height}r${radius}b${bezel.toFixed(1)}d${depth}`
  const hit = mapCache.get(key)
  if (hit) return hit

  const W = Math.max(8, Math.round(width))
  const H = Math.max(8, Math.round(height))
  const r = Math.min(Math.max(radius, 0), W / 2, H / 2)
  const cx = W / 2
  const cy = H / 2
  const hx = W / 2 - r
  const hy = H / 2 - r

  const canvas = document.createElement('canvas')
  canvas.width = W
  canvas.height = H
  const ctx = canvas.getContext('2d')
  if (!ctx) return null

  const img = ctx.createImageData(W, H)
  const dxBuf = new Float32Array(W * H)
  const dyBuf = new Float32Array(W * H)
  const rimBuf = new Float32Array(W * H)
  let maxOff = 0.0001

  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const px = x + 0.5
      const py = y + 0.5
      const d = roundedBoxSdf(px, py, cx, cy, hx, hy, r)
      const idx = y * W + x
      if (d >= 0) continue

      const distIn = -d
      const edgeFactor = 1 - smoothstep(0, bezel, distIn)
      if (edgeFactor <= 0.001) continue

      const eps = 0.75
      const gx = roundedBoxSdf(px + eps, py, cx, cy, hx, hy, r) - roundedBoxSdf(px - eps, py, cx, cy, hx, hy, r)
      const gy = roundedBoxSdf(px, py + eps, cx, cy, hx, hy, r) - roundedBoxSdf(px, py - eps, cx, cy, hx, hy, r)
      const len = Math.hypot(gx, gy) || 1
      const nx = gx / len
      const ny = gy / len

      const mag = Math.pow(edgeFactor, 1.35) * depth
      const dx = -nx * mag
      const dy = -ny * mag
      dxBuf[idx] = dx
      dyBuf[idx] = dy
      maxOff = Math.max(maxOff, Math.abs(dx), Math.abs(dy))

      const lightDot = Math.max(0, -nx * 0.55 - ny * 0.83)
      rimBuf[idx] = Math.pow(edgeFactor, 2.2) * (0.32 + 0.68 * lightDot)
    }
  }

  const scale = Math.max(1, 2 * maxOff + 1)
  const data = img.data
  for (let i = 0; i < W * H; i++) {
    const p = i * 4
    data[p] = Math.round(128 + (dxBuf[i] / maxOff) * 126)
    data[p + 1] = Math.round(128 + (dyBuf[i] / maxOff) * 126)
    data[p + 2] = Math.round(128 + rimBuf[i] * 72)
    data[p + 3] = 255
  }

  ctx.putImageData(img, 0, 0)
  const result: GlassMapResult = { dataUrl: canvas.toDataURL('image/png'), scale, maxOffset: maxOff }
  if (mapCache.size >= MAX_CACHE) {
    const oldest = mapCache.keys().next().value
    if (oldest) mapCache.delete(oldest)
  }
  mapCache.set(key, result)
  return result
}

export function useLiquidGlassFilter(
  width: number,
  height: number,
  radius: number,
  options: { frost?: number; dispersion?: number; depth?: number; enabled?: boolean } = {},
) {
  const uid = useId().replace(/:/g, '')
  const filterId = `mx-lg-${uid}`
  const enabled = (options.enabled ?? true) && supportsSvgBackdropRefraction()
  const frost = options.frost ?? 0.65
  const dispersion = options.dispersion ?? 0.14
  const depth = options.depth ?? 10

  const map = useMemo(() => {
    if (!enabled) return null
    return buildGlassDisplacementMap(width, height, radius, { depth })
  }, [enabled, width, height, radius, depth])

  const svgFilter = useMemo(() => {
    if (!enabled || !map) return null
    const scaleR = map.scale * (1 + dispersion * 0.5)
    const scaleG = map.scale
    const scaleB = map.scale * (1 - dispersion * 0.5)
    return (
      <svg
        aria-hidden
        width="0"
        height="0"
        style={{ position: 'absolute', width: 0, height: 0, pointerEvents: 'none', overflow: 'hidden' }}
      >
        <defs>
          <filter
            id={filterId}
            x="0"
            y="0"
            width={width}
            height={height}
            filterUnits="userSpaceOnUse"
            colorInterpolationFilters="sRGB"
          >
            <feImage href={map.dataUrl} x="0" y="0" width={width} height={height} preserveAspectRatio="none" result="map" />
            <feGaussianBlur in="SourceGraphic" stdDeviation={frost} edgeMode="duplicate" result="blur" />
            <feDisplacementMap in="blur" in2="map" scale={scaleR} xChannelSelector="R" yChannelSelector="G" result="dispR" />
            <feDisplacementMap in="blur" in2="map" scale={scaleG} xChannelSelector="R" yChannelSelector="G" result="dispG" />
            <feDisplacementMap in="blur" in2="map" scale={scaleB} xChannelSelector="R" yChannelSelector="G" result="dispB" />
            <feColorMatrix in="dispR" type="matrix" values="1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0" result="rCh" />
            <feColorMatrix in="dispG" type="matrix" values="0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0" result="gCh" />
            <feColorMatrix in="dispB" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0" result="bCh" />
            <feComposite in="rCh" in2="gCh" operator="arithmetic" k1="0" k2="1" k3="1" k4="0" result="rg" />
            <feComposite in="rg" in2="bCh" operator="arithmetic" k1="0" k2="1" k3="1" k4="0" result="rgb" />
            <feColorMatrix in="map" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 0 1" result="noop" />
            <feColorMatrix
              in="map"
              type="matrix"
              values="0 0 0.55 0 0  0 0 0.55 0 0  0 0 0.55 0 0  0 0 0 1 0"
              result="rim"
            />
            <feComposite in="rgb" in2="rim" operator="arithmetic" k1="0" k2="1" k3="0.65" k4="-0.32" />
          </filter>
        </defs>
      </svg>
    )
  }, [enabled, map, filterId, width, height, frost, dispersion])

  return {
    supported: enabled && Boolean(map),
    backdropFilter: enabled && map ? `url(#${filterId})` : 'blur(10px) saturate(1.75)',
    svgFilter,
  }
}
