import { expect, it } from 'vitest'

// Source contracts only; these do not replace browser layout/visual verification.
const fsModule = 'node:fs'
const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
  readFileSync(path: string, encoding: 'utf8'): string
}
const css = readFileSync('src/features/settings/settings.module.css', 'utf8')
const dialog = readFileSync('src/features/settings/SettingsDialog.tsx', 'utf8')
const system = readFileSync('src/features/settings/sections/SystemSection.tsx', 'utf8')

it('keeps fixed wide two-column desktop settings, narrow drilldown fallback, and container-local rules', () => {
  expect(css).toMatch(/\.dialog\s*\{[^}]*width:\s*min\(60rem,\s*calc\(100vw - 2rem\)\)/)
  expect(css).toMatch(/\.dialog\s*\{[^}]*grid-template-columns:\s*13rem minmax\(0, 1fr\)/)
  expect(css).toMatch(/@media \(max-width:\s*840px\)/)
  expect(css).toMatch(/container:\s*settings-content \/ inline-size/)
  expect(css).toContain('@container settings-content (max-width: 640px)')
  expect(css).toContain('@container settings-content (max-width: 400px)')
  expect(css).toContain('.dirtyBar')
  expect(dialog).toContain('返回设置')
})

it('shows only one source-code row in system settings', () => {
  expect(system.match(/<Row label="源代码"/g)).toHaveLength(1)
})

// 回归：.row 允许换行后，.rowText 若还是 flex:1（basis 0），窄屏上会先和宽控件抢同一行，
// 说明文字被压成一字一行的竖排条（390px 实测 42px 宽 × 300px 高）。basis 必须是非 0 长度。
it('gives row text a non-zero flex-basis so labels wrap instead of collapsing into a vertical strip', () => {
  const block = css.match(/\.rowText\s*\{([^}]*)\}/)?.[1] ?? ''
  expect(block).toMatch(/flex:\s*1\s+1\s+\d+(\.\d+)?(rem|px|em)/)
  expect(block).not.toMatch(/flex:\s*1\s*;/)
})
