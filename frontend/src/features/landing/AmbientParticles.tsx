import { useEffect, useRef } from 'react'
import { useThemeStore } from '../../stores/themeStore'
import s from './landing.module.css'

interface Particle {
  x: number
  y: number
  vx: number
  vy: number
  r: number
  depth: number
  tone: 'ink' | 'amber' | 'live' | 'sage'
  alpha: number
  phase: number
}

interface Ripple {
  x: number
  y: number
  r: number
  maxR: number
  alpha: number
}

/**
 * Full-page fixed ambient knowledge-constellation particle field.
 * Accompanies visitors through every section with subtle scroll parallax,
 * magnetic pointer threads, and soft click ink-ripples.
 */
export function AmbientParticles() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const resolvedTheme = useThemeStore(st => st.resolvedTheme)
  const isDark = resolvedTheme === 'dark'

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const reduced = typeof window !== 'undefined' && Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)
    let width = 0
    let height = 0
    let dpr = 1
    let rafId: number | null = null
    let lastScrollY = window.scrollY

    const pointer = { x: -9999, y: -9999, active: false }
    const particles: Particle[] = []
    const ripples: Ripple[] = []

    const palette = isDark
      ? {
          ink: '238, 234, 226',
          amber: '226, 172, 85',
          live: '228, 85, 58',
          sage: '121, 184, 135',
          line: '226, 172, 85',
          pointerLine: '228, 85, 58',
        }
      : {
          ink: '23, 22, 20',
          amber: '158, 94, 18',
          live: '200, 65, 43',
          sage: '61, 122, 74',
          line: '158, 94, 18',
          pointerLine: '200, 65, 43',
        }

    const seedParticles = (w: number, h: number) => {
      particles.length = 0
      const count = Math.min(76, Math.max(30, Math.round((w * h) / 18500)))
      const tones: Particle['tone'][] = ['ink', 'amber', 'sage', 'ink', 'amber', 'live']
      for (let i = 0; i < count; i++) {
        const angle = (i * 2.39996) % (Math.PI * 2)
        const speed = 0.16 + (i % 5) * 0.055
        const depth = 0.35 + (i % 4) * 0.22
        particles.push({
          x: Math.random() * w,
          y: Math.random() * h,
          vx: Math.cos(angle) * speed,
          vy: Math.sin(angle) * speed,
          r: 1.3 + depth * 1.6,
          depth,
          tone: tones[i % tones.length],
          alpha: 0.22 + depth * 0.24,
          phase: Math.random() * Math.PI * 2,
        })
      }
    }

    const resize = () => {
      width = Math.max(320, window.innerWidth)
      height = Math.max(320, window.innerHeight)
      dpr = Math.min(window.devicePixelRatio || 1, 2)
      canvas.width = Math.round(width * dpr)
      canvas.height = Math.round(height * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      seedParticles(width, height)
    }

    const drawFrame = (time: number) => {
      ctx.clearRect(0, 0, width, height)

      // Smooth scroll parallax delta
      const scrollNow = window.scrollY
      const scrollDelta = scrollNow - lastScrollY
      lastScrollY = scrollNow

      const linkDist = Math.min(142, Math.max(94, width * 0.105))
      const pointerDist = 185

      for (let i = 0; i < particles.length; i++) {
        const p = particles[i]
        if (!reduced) {
          p.x += p.vx
          p.y += p.vy - scrollDelta * 0.18 * p.depth

          if (pointer.active) {
            const dx = pointer.x - p.x
            const dy = pointer.y - p.y
            const d2 = dx * dx + dy * dy
            if (d2 > 140 && d2 < pointerDist * pointerDist) {
              const pull = 0.00022 * (1 - Math.sqrt(d2) / pointerDist)
              p.vx += dx * pull
              p.vy += dy * pull
            }
          }

          p.vx *= 0.995
          p.vy *= 0.995
          const speed = Math.hypot(p.vx, p.vy)
          if (speed < 0.14) {
            p.vx += Math.cos(p.phase + time * 0.0004) * 0.008
            p.vy += Math.sin(p.phase + time * 0.0004) * 0.008
          } else if (speed > 0.78) {
            p.vx = (p.vx / speed) * 0.78
            p.vy = (p.vy / speed) * 0.78
          }

          if (p.x < -16) p.x = width + 16
          if (p.x > width + 16) p.x = -16
          if (p.y < -16) p.y = ((p.y % height) + height) % height
          if (p.y > height + 16) p.y = p.y % height
        }

        // Pairwise constellation links
        for (let j = i + 1; j < particles.length; j++) {
          const q = particles[j]
          const dist = Math.hypot(p.x - q.x, p.y - q.y)
          if (dist < linkDist) {
            const opacity = (1 - dist / linkDist) * (isDark ? 0.19 : 0.13)
            ctx.beginPath()
            ctx.moveTo(p.x, p.y)
            ctx.lineTo(q.x, q.y)
            ctx.strokeStyle = `rgba(${palette.line}, ${opacity.toFixed(3)})`
            ctx.lineWidth = 0.85
            ctx.stroke()
          }
        }

        // Pointer magnetic threads
        if (pointer.active) {
          const pd = Math.hypot(p.x - pointer.x, p.y - pointer.y)
          if (pd < pointerDist) {
            const opacity = (1 - pd / pointerDist) * (isDark ? 0.44 : 0.32)
            ctx.beginPath()
            ctx.moveTo(p.x, p.y)
            ctx.lineTo(pointer.x, pointer.y)
            ctx.strokeStyle = `rgba(${palette.pointerLine}, ${opacity.toFixed(3)})`
            ctx.lineWidth = 1.05
            ctx.stroke()
          }
        }
      }

      // Draw particles with gentle depth halos
      for (const p of particles) {
        const breathe = reduced ? 1 : 0.78 + 0.25 * Math.sin(time * 0.0019 + p.phase)
        const rgb = palette[p.tone]
        const a = Math.min(0.85, p.alpha * breathe)

        if (p.tone === 'live' || p.tone === 'amber' || p.tone === 'sage') {
          ctx.beginPath()
          ctx.arc(p.x, p.y, p.r * 3.2, 0, Math.PI * 2)
          ctx.fillStyle = `rgba(${rgb}, ${(a * 0.15).toFixed(3)})`
          ctx.fill()
        }

        ctx.beginPath()
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2)
        ctx.fillStyle = `rgba(${rgb}, ${a.toFixed(3)})`
        ctx.fill()
      }

      // Click ink ripples
      for (let i = ripples.length - 1; i >= 0; i--) {
        const rp = ripples[i]
        rp.r += 2.8
        rp.alpha *= 0.952
        if (rp.r >= rp.maxR || rp.alpha <= 0.015) {
          ripples.splice(i, 1)
          continue
        }
        ctx.beginPath()
        ctx.arc(rp.x, rp.y, rp.r, 0, Math.PI * 2)
        ctx.strokeStyle = `rgba(${palette.pointerLine}, ${rp.alpha.toFixed(3)})`
        ctx.lineWidth = 1.3
        ctx.stroke()
      }

      if (!reduced && !document.hidden) {
        rafId = requestAnimationFrame(drawFrame)
      }
    }

    const startLoop = () => {
      if (rafId !== null) cancelAnimationFrame(rafId)
      if (reduced) {
        drawFrame(0)
        return
      }
      if (!document.hidden) {
        rafId = requestAnimationFrame(drawFrame)
      }
    }

    resize()
    startLoop()

    const onMove = (e: PointerEvent) => {
      pointer.x = e.clientX
      pointer.y = e.clientY
      pointer.active = true
    }

    const onLeave = () => {
      pointer.active = false
    }

    const onClick = (e: MouseEvent) => {
      if (reduced) return
      ripples.push({ x: e.clientX, y: e.clientY, r: 8, maxR: 138, alpha: isDark ? 0.45 : 0.34 })
    }

    const onVisibility = () => {
      if (document.hidden && rafId !== null) {
        cancelAnimationFrame(rafId)
        rafId = null
      } else if (!document.hidden) {
        startLoop()
      }
    }

    window.addEventListener('resize', resize, { passive: true })
    window.addEventListener('pointermove', onMove, { passive: true })
    window.addEventListener('pointerleave', onLeave)
    window.addEventListener('click', onClick)
    document.addEventListener('visibilitychange', onVisibility)

    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId)
      window.removeEventListener('resize', resize)
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerleave', onLeave)
      window.removeEventListener('click', onClick)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [isDark])

  return <canvas ref={canvasRef} className={s.particleCanvas} aria-hidden="true" />
}
