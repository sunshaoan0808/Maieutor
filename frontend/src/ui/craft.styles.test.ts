import { expect, it } from 'vitest'

// 源码契约，不替代浏览器实测。
const fsModule = 'node:fs'
const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
  readFileSync(path: string, encoding: 'utf8'): string
}
const css = readFileSync('src/ui/craft.module.css', 'utf8')

// 回归：320px 下 ActionStrip 的文字块曾被左侧图标 + 右侧 195px 操作按钮挤到 13px 宽，
// 说明文字变成一字一行（13×261）。修法 = 容器允许换行 + 文字块非 0 basis。
it('lets ActionStrip wrap and gives its body a non-zero flex-basis', () => {
  const strip = css.match(/\.strip\s*\{([^}]*)\}/)?.[1] ?? ''
  expect(strip).toMatch(/flex-wrap:\s*wrap/)
  const body = css.match(/\.stripBody\s*\{([^}]*)\}/)?.[1] ?? ''
  expect(body).toMatch(/flex:\s*1\s+1\s+\d+(\.\d+)?(rem|px|em)/)
  expect(body).not.toMatch(/flex:\s*1\s*;/)
})
