#!/usr/bin/env node
/**
 * 把 foliate-js（MIT）里做 EPUB 阅读所需的最小文件集同步进 frontend/vendor/foliate-js/。
 *
 * 用法：
 *   node scripts/sync-foliate.mjs           # 同步（幂等：内容一样就不动 mtime）
 *   node scripts/sync-foliate.mjs --check   # 只校验，不一致 exit 1（CI 用）
 *
 * 设计约束：
 * - 只拿上游 johnfactotum/foliate-js 原版文件，不拷任何第三方 fork 里被改过路径的副本。
 * - 白名单式拷贝：epub.js 的运行时依赖闭包只有 epubcfi.js，其余都无相对 import，
 *   所以不需要 view.js（它带 ./vendor/zip.js、./vendor/fflate.js、vendor/pdfjs 一堆动态 import）。
 * - 上游 commit 固定，改动必须显式改 PINNED_REVISION 并在 PR 里说明原因。
 */
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { tmpdir } from 'node:os'

const REPOSITORY = 'https://github.com/johnfactotum/foliate-js'
const PINNED_REVISION = '78914aef4466eb960965702401634c2cb348e9b1'
const UPSTREAM_DIR = join(tmpdir(), 'foliate-upstream')

// epub.js 的 import 闭包 + 分页/覆盖层/搜索（三者无相对 import）
const FILES = [
  'epub.js',
  'epubcfi.js',
  'progress.js',
  'overlayer.js',
  'text-walker.js',
  'paginator.js',
  'search.js',
  'LICENSE',
]

const FRONTEND_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const TARGET_DIR = join(FRONTEND_DIR, 'vendor', 'foliate-js')
const checkOnly = process.argv.slice(2).includes('--check')

const extra = process.argv.slice(2).filter((a) => a !== '--check')
if (extra.length) {
  console.error(`未知参数: ${extra.join(', ')}`)
  process.exit(2)
}

function ensureUpstream() {
  if (!existsSync(join(UPSTREAM_DIR, '.git'))) {
    execFileSync('git', ['clone', '--depth', '1', REPOSITORY, UPSTREAM_DIR], { stdio: 'inherit' })
    return
  }
  // 已有缓存：确保 revision 存在，否则重新拉
  try {
    execFileSync('git', ['-C', UPSTREAM_DIR, 'cat-file', '-e', `${PINNED_REVISION}^{commit}`], { stdio: 'pipe' })
  } catch {
    execFileSync('git', ['-C', UPSTREAM_DIR, 'fetch', '--depth', '1', 'origin', PINNED_REVISION], { stdio: 'inherit' })
  }
}

function readAtRev(file) {
  return execFileSync('git', ['-C', UPSTREAM_DIR, 'show', `${PINNED_REVISION}:${file}`], { maxBuffer: 32 * 1024 * 1024 })
}

const sha256 = (buf) => createHash('sha256').update(buf).digest('hex')

ensureUpstream()

const upstreamHead = execFileSync('git', ['-C', UPSTREAM_DIR, 'rev-parse', 'HEAD'], { encoding: 'utf8' }).trim()
if (!checkOnly) mkdirSync(TARGET_DIR, { recursive: true })

const stale = []
const missing = []
const written = []

for (const name of FILES) {
  const upstreamBuf = readAtRev(name)
  const targetPath = join(TARGET_DIR, name)
  const localBuf = existsSync(targetPath) ? readFileSync(targetPath) : null

  if (!localBuf) {
    missing.push(name)
    if (!checkOnly) {
      writeFileSync(targetPath, upstreamBuf)
      written.push(name)
    }
    continue
  }
  if (sha256(localBuf) !== sha256(upstreamBuf)) {
    stale.push(name)
    if (!checkOnly) {
      writeFileSync(targetPath, upstreamBuf)
      written.push(name)
    }
  }
}

const stampPath = join(TARGET_DIR, 'UPSTREAM.md')
const stamp = [
  '# foliate-js (vendored)',
  '',
  `- 上游：${REPOSITORY}`,
  `- 固定 commit：\`${PINNED_REVISION}\``,
  `- 许可：MIT（见同目录 LICENSE，版权归 John Factotum）`,
  `- 文件白名单：${FILES.join('、')}`,
  '- 由 `frontend/scripts/sync-foliate.mjs` 生成，**不要手改本目录**。',
  '- 为什么不含 `view.js`：它带 `./vendor/zip.js`、`./vendor/fflate.js`、`vendor/pdfjs/*` 等动态 import，',
  '  是给「全家桶阅读器」用的；我们只要 EPUB 解析 + CFI + 分页，自己写 React 外壳更可控。',
  '',
].join('\n')

if (checkOnly) {
  const stampOk = existsSync(stampPath) && readFileSync(stampPath, 'utf8') === stamp
  if (missing.length || stale.length || !stampOk) {
    if (missing.length) console.error(`[check] 缺文件: ${missing.join(', ')}`)
    if (stale.length) console.error(`[check] 内容不一致: ${stale.join(', ')}`)
    if (!stampOk) console.error('[check] UPSTREAM.md 缺失或与固定 commit 不匹配')
    console.error('[check] 跑 `node scripts/sync-foliate.mjs` 修正')
    process.exit(1)
  }
  console.log(`[check] ok: ${FILES.length} files @ ${PINNED_REVISION.slice(0, 12)}`)
  process.exit(0)
}

const stampStale = !existsSync(stampPath) || readFileSync(stampPath, 'utf8') !== stamp
if (stampStale) {
  writeFileSync(stampPath, stamp)
  written.push('UPSTREAM.md')
}

if (written.length) {
  console.log(`[sync] 更新 ${written.length} 个文件 @ ${PINNED_REVISION.slice(0, 12)} → ${TARGET_DIR}`)
  for (const n of written) console.log(`  + ${n}`)
} else {
  console.log(`[sync] 已是最新 @ ${PINNED_REVISION.slice(0, 12)}（本地缓存 HEAD ${upstreamHead.slice(0, 12)}）`)
}
