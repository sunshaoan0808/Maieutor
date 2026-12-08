import { describe, expect, it } from 'vitest'

// Read source directly: Vitest intentionally mocks CSS imports by default.
// Keep this test's Node-only dependency out of the browser tsconfig's types.
const fsModule = 'node:fs'
const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
  readFileSync(path: string, encoding: 'utf8'): string
}
const controls = readFileSync('src/ui/controls.module.css', 'utf8')
const forms = readFileSync('src/ui/forms.module.css', 'utf8')
const layout = readFileSync('src/ui/layout.module.css', 'utf8')
const tokens = readFileSync('src/design/tokens.css', 'utf8')

// Static contract checks, NOT a browser layout/paint or visual acceptance test.
// The owned rules use flat selectors. Simulated state attributes let jsdom match
// selectors while this small cascade model preserves specificity/source order.
function cascade(css: string, element: HTMLElement) {
  const rules = Array.from(css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g))
    .flatMap(([, selectors, body], order) => selectors.trim().split(',').flatMap(selector => {
      const simulated = selector.trim().replace(/:(focus-within|focus-visible|focus|hover|active)\b/g,
        (_, state: string) => `[data-test-${state}]`)
      if (!element.matches(simulated)) return []
      const specificity = (simulated.match(/\.[\w-]+|\[[^\]]+\]|:[\w-]+/g) ?? []).length
      return [{ body, order, specificity }]
    }))
    .sort((a, b) => a.specificity - b.specificity || a.order - b.order)
  const result: Record<string, string> = {}
  for (const { body } of rules) {
    for (const declaration of body.split(';')) {
      const colon = declaration.indexOf(':')
      if (colon < 0) continue
      const key = declaration.slice(0, colon).trim()
      const value = declaration.slice(colon + 1).trim()
      result[key] = value
      if (key === 'border') {
        result['border-width'] = value.split(/\s/)[0]
        result['border-color'] = value.match(/var\(--[\w-]+\)/)?.[0] ?? 'currentColor'
      }
      if (key === 'outline') result['outline-color'] = value.match(/var\(--[\w-]+\)/)?.[0] ?? 'currentColor'
    }
  }
  return result
}

function element(className: string, states: string[] = [], attributes: Record<string, string> = {}) {
  const el = document.createElement('button')
  el.className = className
  for (const state of states) el.setAttribute(`data-test-${state}`, '')
  for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value)
  return el
}

describe('static CSS state cascade contracts', () => {
  for (const [name, focus] of [['control', 'focus-within'], ['textarea', 'focus']] as const) {
    it(`${name} keeps glass sheen, hover, focus and invalid borders after all overrides`, () => {
      expect(cascade(forms, element(name))['border-width']).toBe('1px')
      expect(cascade(forms, element(name))['box-shadow']).toContain('var(--mx-sheen)')
      expect(cascade(forms, element(name, ['hover']))['border-color']).toBe('var(--mx-border-strong)')
      const focused = cascade(forms, element(name, ['hover', focus, 'focus-visible']))
      expect(focused['border-color']).toBe('var(--mx-focus-color)')
      expect(focused.outline).toBe('2px solid var(--mx-focus-color)')
      const invalid = cascade(forms, element(name, ['hover', focus, 'focus-visible'], { 'data-invalid': 'true' }))
      expect(invalid['border-width']).toBe('1px')
      expect(invalid['border-color']).toBe('var(--mx-danger)')
      expect(invalid['outline-color']).toBe('var(--mx-danger)')
    })
  }
  for (const [tone, border] of [['sunken', 'transparent'], ['ink', 'var(--mx-ink-line)'], ['evidence', 'var(--mx-evidence-line)']]) {
    it(`Sheet ${tone} retains its actual tone border including elevated combination`, () => {
      const style = cascade(layout, element('sheet', [], { 'data-tone': tone, 'data-elevated': 'true' }))
      expect(style['border-width']).toBe('1px')
      expect(style['border-color']).toBe(border)
      expect(style['box-shadow']).toBe('none')
    })
  }
  it('Sheet still has sheen and elevated material by default', () => {
    const style = cascade(layout, element('sheet', [], { 'data-elevated': 'true' }))
    expect(style['box-shadow']).toContain('var(--mx-sheen)')
    expect(style['box-shadow']).toContain('var(--mx-shadow-md)')
  })
  it('all Button variants suppress hover/press changes while busy', () => {
    // :global is only used for theme overrides (not interaction).
    const css = controls.replace(/:global\([^)]*\)\s*\.primary\s*\{[^}]*\}/g, '')
    for (const variant of ['primary', 'secondary', 'ghost', 'soft', 'evidence', 'danger', 'dangerSolid', 'hero', 'editorial']) {
      const busy = { 'aria-busy': 'true', 'aria-disabled': 'true' }
      const idle = cascade(css, element(`btn ${variant}`, [], busy))
      const pressed = cascade(css, element(`btn ${variant}`, ['hover', 'active'], busy))
      expect(pressed, variant).toEqual(idle)
      expect(pressed.transform, variant).toBeUndefined()
      expect(pressed.opacity, variant).toBeUndefined()
    }
  })
  it('uses semantic foregrounds for danger and Switch states', () => {
    expect(cascade(controls, element('dangerSolid')).color).toBe('var(--mx-on-danger)')
    const toggle = element('switch', [], { 'data-state': 'unchecked' })
    const thumb = element('switchThumb')
    toggle.append(thumb)
    expect(cascade(forms, thumb).background).toBe('var(--mx-switch-thumb)')
    toggle.setAttribute('data-state', 'checked')
    expect(cascade(forms, thumb).background).toBe('var(--mx-on-ink)')
  })
})

function theme(dark: boolean) {
  const blocks = [...tokens.matchAll(/(?:\:root(?:\[data-mx-theme='dark'\])?)\s*\{([^}]+)\}/g)]
  const values: Record<string, string> = {}
  for (const [, body] of blocks.slice(0, dark ? 2 : 1)) {
    for (const [, name, value] of body.matchAll(/(--[\w-]+):\s*([^;]+);/g)) values[name] = value.trim()
  }
  const resolve = (value: string): string => value.startsWith('var(') ? resolve(values[value.slice(4, -1)]) : value
  return (name: string) => resolve(values[name])
}

function rgb(value: string): number[] {
  if (value.startsWith('#')) return value.slice(1).match(/../g)!.map(v => parseInt(v, 16) / 255)
  const channels = value.match(/[\d.]+/g)!.map(Number)
  return [...channels.slice(0, 3).map(v => v / 255), channels[3] ?? 1]
}
function composite(foreground: number[], background: number[]): number[] {
  const alpha = foreground[3] ?? 1
  return foreground.slice(0, 3).map((v, i) => v * alpha + background[i] * (1 - alpha))
}
function luminance(color: number[]) {
  const linear = color.map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
  return linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722
}
function contrast(foreground: string, background: string, underlay = '#FFFFFF') {
  const bg = composite(rgb(background), rgb(underlay))
  const fg = composite(rgb(foreground), bg)
  const [low, high] = [luminance(fg), luminance(bg)].sort((a, b) => a - b)
  return (high + 0.05) / (low + 0.05)
}

describe('WCAG sRGB relative-luminance contrast (actual theme token pairs)', () => {
  it('checks the calculator against known opaque and alpha composites', () => {
    expect(contrast('#000000', '#FFFFFF')).toBe(21)
    expect(contrast('#FFFFFF', '#FFFFFF')).toBe(1)
    expect(contrast('rgba(0, 0, 0, 0.5)', '#FFFFFF')).toBeCloseTo(3.97665, 4)
  })
  for (const dark of [false, true]) {
    const get = theme(dark)
    const label = dark ? 'dark' : 'light'
    it(`${label}: danger solid text meets AA 4.5:1 in default and hover`, () => {
      for (const background of ['--mx-danger', '--mx-danger-hover']) {
        expect(contrast(get('--mx-on-danger'), get(background)), background).toBeGreaterThanOrEqual(4.5)
      }
    })
    it(`${label}: Switch thumb/track meets non-text 3:1 in both states`, () => {
      expect(contrast(get('--mx-switch-thumb'), get('--mx-surface-3'))).toBeGreaterThanOrEqual(3)
      expect(contrast(get('--mx-on-ink'), get('--mx-ink'))).toBeGreaterThanOrEqual(3)
    })
    it(`${label}: offset focus and invalid focus outlines meet 3:1 on owned opaque surfaces`, () => {
      for (const background of ['--mx-canvas', '--mx-sunken', '--mx-surface', '--mx-raised', '--mx-surface-2', '--mx-surface-3']) {
        for (const foreground of ['--mx-focus-color', '--mx-danger']) {
          expect(contrast(get(foreground), get(background)), `${foreground} / ${background}`).toBeGreaterThanOrEqual(3)
        }
      }
    })
  }
})
