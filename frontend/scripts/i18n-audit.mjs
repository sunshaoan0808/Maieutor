import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { collectUiStrings } from './uiI18nTransform.mjs'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '..')
const src = path.join(root, 'src')
const dict = JSON.parse(fs.readFileSync(path.join(src, 'i18n', 'en-US.json'), 'utf8'))

const exts = new Set(['.ts', '.tsx'])
const importRe = /(?:from\s*|import\s*\(|import\s*)['\"]([^'\"]+)['\"]/g

function resolveImport(from, spec) {
  if (!spec.startsWith('.')) return null
  const base = path.resolve(path.dirname(from), spec)
  const candidates = path.extname(base)
    ? [base]
    : [...exts].map(ext => base + ext).concat([...exts].map(ext => path.join(base, 'index' + ext)))
  return candidates.find(file => fs.existsSync(file) && fs.statSync(file).isFile()) ?? null
}

function reachable(entry) {
  const seen = new Set()
  const stack = [entry]
  while (stack.length) {
    const file = stack.pop()
    if (!file || seen.has(file)) continue
    seen.add(file)
    const code = fs.readFileSync(file, 'utf8')
    for (const match of code.matchAll(importRe)) {
      const next = resolveImport(file, match[1])
      if (next && !seen.has(next)) stack.push(next)
    }
  }
  return seen
}

const files = reachable(path.join(src, 'main.tsx'))
const usages = new Map()
for (const file of files) {
  if (!exts.has(path.extname(file)) || /\.(test|spec)\./.test(file) || file.includes(path.join('src', 'i18n'))) continue
  const code = fs.readFileSync(file, 'utf8')
  for (const source of collectUiStrings(code, file)) {
    if (!source) continue
    if (!usages.has(source)) usages.set(source, [])
    usages.get(source).push(path.relative(src, file))
  }
}

// Only date-fragment tokens are forbidden here. Other short Chinese keys
// (e.g. 保存, 删除) are legitimate action labels and must remain translatable.
const dateFragments = ['年', '月', '日', '周', '星期'].filter(key => Object.hasOwn(dict, key))
if (dateFragments.length) {
  console.error('Date fragments cannot be translated separately: ' + dateFragments.join(', ') +
    '. Use locale-aware helpers in lib/dates.ts instead.')
  process.exitCode = 1
}

const missing = [...usages.entries()]
  .filter(([source]) => !dict[source])
  .sort((a, b) => a[0].localeCompare(b[0], 'zh-CN'))

if (missing.length) {
  console.error(`Missing English UI translations: ${missing.length}`)
  for (const [source, refs] of missing) console.error(`${source}\t${refs[0]}`)
  process.exitCode = 1
} else {
  console.log(`i18n audit ok: ${usages.size} user-facing source strings translated`)
}
