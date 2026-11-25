import { readdirSync, readFileSync, statSync } from 'node:fs'
import path from 'node:path'

const srcDir = path.resolve(import.meta.dirname, '..', 'src')

function walk(dir, exts, out = []) {
  for (const name of readdirSync(dir)) {
    const full = path.join(dir, name)
    const st = statSync(full)
    if (st.isDirectory()) walk(full, exts, out)
    else if (exts.some(ext => full.endsWith(ext))) out.push(full)
  }
  return out
}

const defined = new Set()
for (const file of walk(srcDir, ['.css'])) {
  const text = readFileSync(file, 'utf8')
  for (const m of text.matchAll(/(--mx-[a-zA-Z0-9_-]+)\s*:/g)) defined.add(m[1])
}
for (const file of walk(srcDir, ['.tsx', '.ts'])) {
  const text = readFileSync(file, 'utf8')
  for (const m of text.matchAll(/['"](--mx-[a-zA-Z0-9_-]+)['"]\s*:/g)) defined.add(m[1])
}

const missing = new Map()
for (const file of walk(srcDir, ['.css'])) {
  const text = readFileSync(file, 'utf8')
  for (const m of text.matchAll(/var\(\s*(--mx-[a-zA-Z0-9_-]+)/g)) {
    if (!defined.has(m[1])) {
      const rel = path.relative(srcDir, file)
      if (!missing.has(m[1])) missing.set(m[1], new Set())
      missing.get(m[1]).add(rel)
    }
  }
}

if (missing.size > 0) {
  console.error(`Undefined --mx-* CSS tokens found (${missing.size}):`)
  for (const [token, files] of missing.entries()) {
    console.error(`  ${token}: ${[...files].join(', ')}`)
  }
  process.exit(1)
}
console.log(`CSS tokens audit ok: ${defined.size} tokens defined, 0 undefined usages.`)
