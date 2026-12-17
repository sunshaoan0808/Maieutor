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
