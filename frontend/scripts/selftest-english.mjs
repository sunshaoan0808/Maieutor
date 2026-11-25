// English-language browser acceptance for a disposable local account and database.
// Never points at an existing production server or imports private provider keys.
// Run: MNEMOX_ENGLISH_E2E_ALLOW_SYNTHETIC_WRITES=1 node frontend/scripts/selftest-english.mjs
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createWriteStream, existsSync } from 'node:fs'
import { mkdir, mkdtemp, writeFile } from 'node:fs/promises'
import { createServer } from 'node:net'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

if (process.env.MNEMOX_ENGLISH_E2E_ALLOW_SYNTHETIC_WRITES !== '1') {
  throw new Error('Explicit synthetic-write authorization required.')
}
if (process.env.MNEMOX_E2E_BASE_URL || process.env.MNEMOX_CORE_E2E_BASE_URL) {
  throw new Error('This runner will not contact an existing backend.')
}
const repo = resolve(fileURLToPath(new URL('../..', import.meta.url)))
const frontend = join(repo, 'frontend')
const backend = join(repo, 'backend')
const python = ['venv', '.venv'].map(x => join(backend, x, 'bin/python')).find(existsSync)
if (!python) throw new Error('Install the backend virtual environment before browser acceptance.')
const { chromium } = await import('playwright')
const apiPort = 18196, uiPort = 15190
const base = `http://127.0.0.1:${uiPort}`
const apiBase = `http://127.0.0.1:${apiPort}`
await mkdir(join(repo, 'output/english-browser'), { recursive: true })
const artifacts = await mkdtemp(join(repo, 'output/english-browser/run-'))
const childEnv = Object.fromEntries(['PATH', 'HOME', 'USER', 'LANG'].filter(k => process.env[k])
  .map(k => [k, process.env[k]]))
Object.assign(childEnv, {
  PYTHONPATH: backend, PYTHONUNBUFFERED: '1', ENVIRONMENT: 'test', DEBUG: 'false',
  DATABASE_URL: `sqlite+aiosqlite:///${join(artifacts, 'english.sqlite')}`,
  MNEMOX_DATA_DIR: join(artifacts, 'data'),
  SECRET_KEY: 'disposable-english-browser-secret-acceptance-only',
  RAG_ENABLED: 'false', MCP_ENABLED: 'false',
  RATE_LIMIT_ENABLED: 'false', KNOWLEDGE_V2_ENABLED: 'false',
  KNOWLEDGE_LLM_EXTRACTION_ENABLED: 'false', OUTBOX_WORKER_ENABLED: 'false',
  AGENT_RUNTIME_SCHEDULER_ENABLED: 'false',
  GRAPH_BACKEND: 'sql', NEO4J_GRAPH_ENABLED: 'false', GRAPHITI_EPISODES_ENABLED: 'false',
  PUBLIC_BASE_URL: 'https://english-browser.invalid', CORS_ORIGINS: JSON.stringify([base]),
  OMP_NUM_THREADS: '1', OPENBLAS_NUM_THREADS: '1', GOMAXPROCS: '1',
})
const children = [], messages = []
let browser
function start(name, bin, args, cwd, env) {
  const out = createWriteStream(join(artifacts, name + '.log'))
  const child = spawn(bin, args, { cwd, env, detached: true, stdio: ['ignore', 'pipe', 'pipe'] })
  child.stdout.pipe(out); child.stderr.pipe(out)
  children.push(child)
  return child
}
async function free(port) {
  const s = createServer()
  await new Promise((ok, fail) => s.once('error', fail).listen(port, '127.0.0.1', ok))
  await new Promise(ok => s.close(ok))
}
async function ready(url, child) {
  for (let i = 0; i < 180; i++) {
    if (child.exitCode !== null) throw new Error('Backend/UI process stopped; see ' + artifacts)
    try {
      if ((await fetch(url, { signal: AbortSignal.timeout(1200) })).ok) return
    } catch {}
    await new Promise(ok => setTimeout(ok, 400))
  }
  throw new Error('No ready server: ' + url)
}
async function visibleChinese(page) {
  return await page.evaluate(() => {
    const regex = /[\u3400-\u9fff]/
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    const results = []
    while (walker.nextNode()) {
      const node = walker.currentNode
      const parent = node.parentElement
      if (!parent || !regex.test(node.nodeValue || '')) continue
      if (parent.closest('[data-user-content], [aria-hidden="true"], script, style, textarea, code, pre')) continue
      const style = getComputedStyle(parent)
      const rect = parent.getBoundingClientRect()
      if (style.visibility === 'hidden' || style.display === 'none' || !rect.width || !rect.height) continue
      results.push((node.nodeValue || '').trim().slice(0, 160))
    }
    return [...new Set(results)].filter(Boolean).slice(0, 35)
  })
}
async function dismissIntroduction(page) {
  const later = page.getByRole('button', { name: /稍后再说|Maybe later|Not now|Later/ })
  if (await later.count() && await later.first().isVisible()) await later.first().click()
}
try {
  await free(apiPort); await free(uiPort)
  const apiProcess = start('backend', python, ['-m', 'uvicorn', 'app.main:app',
    '--host', '127.0.0.1', '--port', String(apiPort)], artifacts, childEnv)
  await ready(apiBase + '/health', apiProcess)
  const viteProcess = start('vite', process.execPath, [
    '--v8-pool-size=1', join(frontend, 'node_modules/vite/bin/vite.js'),
    '--host', '127.0.0.1', '--port', String(uiPort), '--strictPort',
  ], frontend, { ...childEnv, NODE_OPTIONS: '--max-old-space-size=1536',
    MNEMOX_API_PROXY_TARGET: apiBase, MNEMOX_DEV_HOST: '127.0.0.1' })
  await ready(base, viteProcess)

  const executablePath = process.env.MNEMOX_ENGLISH_E2E_CHROME_PATH
  if (executablePath && !existsSync(executablePath)) throw new Error('Missing requested Chromium binary: ' + executablePath)
  browser = await chromium.launch({ headless: true,
    ...(executablePath ? { executablePath } : {}),
    args: ['--renderer-process-limit=2', '--num-raster-threads=1', '--disable-gpu', '--no-sandbox'] })
  const context = await browser.newContext({ viewport: { width: 1366, height: 900 },
    timezoneId: 'Asia/Shanghai' })
  const page = await context.newPage()
  page.setDefaultTimeout(15_000)
  await page.goto(base + '/login', { waitUntil: 'domcontentloaded' })
  const account = await page.evaluate(async () => {
    const { register } = await import('/src/services/authApi.ts')
    const { useAuthStore } = await import('/src/stores/authStore.ts')
    const username = 'english_ui_' + crypto.randomUUID().slice(0, 8)
    const password = 'Synthetic-only-' + crypto.randomUUID()
    await register(username, username + '@example.com', password)
    await useAuthStore.getState().login(username, password)
    return username
  })
  await dismissIntroduction(page)
  const imported = await page.evaluate(async () => {
    // Use the production API client so account-bound and CSRF/session headers
    // match normal UI requests; all actions still target disposable loopback.
    const { apiFetch } = await import('/src/services/apiClient.ts')
    await apiFetch('/api/auth/locale', {
      method: 'PUT', body: JSON.stringify({ locale: 'en-US' }),
    })
    localStorage.setItem('mx_locale', 'en-US')
    return await apiFetch('/api/system/demo-seed', { method: 'POST' })
  })
  assert.equal(imported.already_seeded, false)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await dismissIntroduction(page)
  const routes = ['/today', '/', '/materials', '/notes', '/plans', '/eda', '/agent']
  for (const route of routes) {
    await page.goto(base + route, { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(1000)
    await dismissIntroduction(page)
    const hits = await visibleChinese(page)
    messages.push({ route, hits })
    console.log(route, hits.length ? 'MIXED_LANGUAGE ' + JSON.stringify(hits) : 'ENGLISH_OK')
    if (hits.length) await page.screenshot({ path: join(artifacts, 'mixed-' + (route.replaceAll('/', '') || 'coach') + '.png'),
      animations: 'disabled' })
  }
  const data = await page.evaluate(async () => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    return (await apiFetch('/api/auth/me')).locale
  })
  assert.equal(data, 'en-US')
  await writeFile(join(artifacts, 'results.json'), JSON.stringify({ account, messages }, null, 2))
  const failing = messages.filter(item => item.hits.length)
  if (failing.length) throw new Error('Visible Chinese remained on routes: ' + failing.map(x => x.route).join(', '))
  console.log('ENGLISH_BROWSER_ALL_NAV_PASS', routes.length, 'routes')
} finally {
  if (browser) await browser.close().catch(() => {})
  for (const child of children.reverse()) {
    try { process.kill(-child.pid, 'SIGTERM') } catch {}
  }
  console.log('English browser artifacts: ' + artifacts)
}
