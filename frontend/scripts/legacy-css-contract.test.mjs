// @vitest-environment node
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { expect, it } from 'vitest'

it('keeps all runtime sources independent of removed legacy global CSS', () => {
  const script = fileURLToPath(new URL('./legacy-css-contract.mjs', import.meta.url))
  const report = JSON.parse(execFileSync(process.execPath, [script], { encoding: 'utf8', timeout: 30_000 }))
  expect(report.errors).toEqual([])
  expect(report.routes).toContain('/today')
  expect(report.routes).toContain('/notes')
  expect(report.routes).toContain('/plans')
  expect(report.reachableModulesAndStyles).toBeGreaterThan(100)
})
