import { expect, it } from 'vitest'

// 源码契约，不替代浏览器实测。
const fsModule = 'node:fs'
const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
  readFileSync(path: string, encoding: 'utf8'): string
}
const css = readFileSync('src/features/roadmap/roadmap.module.css', 'utf8')

// 回归：@media(max-width:920px) 里的单列覆盖被本文件后段的双列规则（同为单类选择器、
// 后出现者胜出）吃掉，移动端左列只剩 ~23px，路线版图岛屿标题被压成一字一行（46×252）。
it('keeps the mobile single-column rule after the desktop two-column rule', () => {
  const desktop = css.indexOf('minmax(0,1.45fr)')
  const mobile = css.lastIndexOf('@media (max-width:920px)')
  expect(desktop).toBeGreaterThan(-1)
  expect(mobile).toBeGreaterThan(desktop)
  expect(css.slice(mobile)).toMatch(/\.columns\{grid-template-columns:minmax\(0,1fr\);\}/)
})
