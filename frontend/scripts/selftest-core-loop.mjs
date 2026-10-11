// Real HTTP acceptance against this checkout, with synthetic data and no API mocks.
// Install browser once: PLAYWRIGHT_BROWSERS_PATH=$PWD/output/playwright-browsers node frontend/node_modules/playwright/cli.js install chromium --only-shell
// Run: MNEMOX_CORE_E2E_ALLOW_SYNTHETIC_WRITES=1 node frontend/scripts/selftest-core-loop.mjs
// Set MNEMOX_CORE_E2E_DOCKER_BACKEND=1 to use the existing mnemox-backend image with current source mounted read-only.
// A resource-isolated, disposable Chromium may be supplied with MNEMOX_CORE_E2E_CDP_URL=http://127.0.0.1:19223.
// Starts and cleans up its own loopback servers; never accepts an existing backend URL.
// The optional disposable CDP browser is caller-owned; all contexts created here are closed.
// Results, screenshots and failure diagnostics stay under output/core-20261007/browser-*; the database/data are deleted.
import assert from 'node:assert/strict'
import { spawn, execFile } from 'node:child_process'
import { createWriteStream, existsSync } from 'node:fs'
import { mkdir, mkdtemp, writeFile, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { basename, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

if (process.env.MNEMOX_CORE_E2E_ALLOW_SYNTHETIC_WRITES !== '1') {
  throw new Error('Set MNEMOX_CORE_E2E_ALLOW_SYNTHETIC_WRITES=1 to create isolated synthetic test data')
}
if (process.env.MNEMOX_E2E_BASE_URL || process.env.MNEMOX_CORE_E2E_BASE_URL) {
  throw new Error('This runner only uses its own isolated servers; remove base URL overrides')
}
const repo = resolve(fileURLToPath(new URL('../..', import.meta.url)))
process.env.PLAYWRIGHT_BROWSERS_PATH ||= join(repo, 'output/playwright-browsers')
const { chromium } = await import('playwright')
const frontend = join(repo, 'frontend')
const backend = join(repo, 'backend')
const dockerBackend = process.env.MNEMOX_CORE_E2E_DOCKER_BACKEND === '1'
const backendImage = process.env.MNEMOX_CORE_E2E_BACKEND_IMAGE || 'mnemox-backend'
if (backendImage !== 'mnemox-backend' && !/^mnemox-backend:core-[0-9a-f]{12}$/.test(backendImage)) {
  throw new Error('Use mnemox-backend or an immutable mnemox-backend:core-<12 lowercase hex> test image')
}
const python = ['venv', '.venv'].map(name => join(backend, name, 'bin/python')).find(existsSync)
if (!python && !dockerBackend) throw new Error('Install backend dependencies in backend/venv or backend/.venv first')
const cdp = process.env.MNEMOX_CORE_E2E_CDP_URL
if (cdp && cdp !== 'http://127.0.0.1:19223') {
  throw new Error('The optional disposable Chromium CDP endpoint must be http://127.0.0.1:19223')
}
const apiPort = 18193
const uiPort = 15188
const base = `http://127.0.0.1:${uiPort}`
const apiBase = `http://127.0.0.1:${apiPort}`
await mkdir(join(repo, 'output/core-20261007'), { recursive: true })
const artifacts = await mkdtemp(join(repo, 'output/core-20261007/browser-'))
process.env.TMPDIR = artifacts
const backendContainer = dockerBackend ? `mnemox-core-api-${basename(artifacts).toLowerCase()}` : null
// Whitelist environment: no inherited provider keys, DATABASE_URL or production settings.
const childEnv = Object.fromEntries(['PATH', 'HOME', 'USER', 'LANG'].filter(k => process.env[k]).map(k => [k, process.env[k]]))
Object.assign(childEnv, {
  PYTHONPATH: backend, PYTHONUNBUFFERED: '1', ENVIRONMENT: 'test', DEBUG: 'false',
  DATABASE_URL: `sqlite+aiosqlite:///${join(artifacts, 'acceptance.db')}`,
  MNEMOX_DATA_DIR: join(artifacts, 'data'), SECRET_KEY: 'isolated-core-browser-acceptance-secret-not-for-production',
  RAG_ENABLED: 'false', MCP_ENABLED: 'true', PUBLIC_BASE_URL: 'https://mnemox-acceptance.invalid', RATE_LIMIT_ENABLED: 'false',
  OUTBOX_WORKER_ENABLED: 'false', AGENT_RUNTIME_SCHEDULER_ENABLED: 'false',
  KNOWLEDGE_V2_ENABLED: 'false', KNOWLEDGE_LLM_EXTRACTION_ENABLED: 'false',
  GRAPH_BACKEND: 'sql', NEO4J_GRAPH_ENABLED: 'false', GRAPHITI_EPISODES_ENABLED: 'false',
  CORS_ORIGINS: JSON.stringify([base]), MNEMOX_CORE_E2E_ALLOW_SYNTHETIC_WRITES: '1',
  OMP_NUM_THREADS: '1', OPENBLAS_NUM_THREADS: '1', TOKENIZERS_PARALLELISM: 'false',
  RAYON_NUM_THREADS: '1', GOMAXPROCS: '1', UV_THREADPOOL_SIZE: '1',
})
const servers = []
const contexts = []
const results = []
const browserErrors = []
const serverErrors = []
let browser
let page
let failure
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))
async function reserveCheck(port) {
  const server = createServer()
  await new Promise((resolve, reject) => server.once('error', reject).listen(port, '127.0.0.1', resolve))
  await new Promise(resolve => server.close(resolve))
}
function start(name, executable, args, cwd, env) {
  const output = createWriteStream(join(artifacts, `${name}.log`))
  const child = spawn(executable, args, { cwd, env, detached: process.platform !== 'win32', stdio: ['ignore', 'pipe', 'pipe'] })
  child.stdout.pipe(output)
  child.stderr.pipe(output)
  child.on('error', error => { child.startError = error })
  servers.push({ child, output, name })
  return child
}
async function waitReady(url, child) {
  const until = Date.now() + 90_000
  while (Date.now() < until) {
    if (child.startError) throw child.startError
    if (child.exitCode !== null) throw new Error(`Server exited with ${child.exitCode}; inspect ${artifacts}`)
    try { if ((await fetch(url, { signal: AbortSignal.timeout(2000) })).ok) return } catch {}
    await delay(300)
  }
  throw new Error(`Server readiness timed out: ${url}`)
}
async function eventually(check, label, timeout = 20_000) {
  const until = Date.now() + timeout
  let last
  while (Date.now() < until) {
    try { if (await check()) return } catch (error) { last = error }
    await delay(150)
  }
  throw new Error(`${label}${last ? `: ${last.message}` : ''}`)
}
async function api(p, path, method = 'GET', body, expectedStatus) {
  const result = await p.evaluate(async ({ path, method, body }) => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    try { return { ok: true, data: await apiFetch(path, { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) }) } }
    catch (error) { return { ok: false, status: error.status, message: error.message } }
  }, { path, method, body })
  if (expectedStatus) { assert.equal(result.status, expectedStatus, `${method} ${path}: ${JSON.stringify(result)}`); return result }
  assert(result.ok, `${method} ${path}: ${JSON.stringify(result)}`)
  return result.data
}
function record(name) { results.push(name); console.log(`PASS ${name}`) }
async function register(p) {
  await p.goto(`${base}/login`, { waitUntil: 'networkidle' })
  const username = await p.evaluate(async () => {
    const { register } = await import('/src/services/authApi.ts')
    const { useAuthStore } = await import('/src/stores/authStore.ts')
    const username = `core_e2e_${crypto.randomUUID().slice(0, 8)}`
    const password = `Synthetic-only-${crypto.randomUUID()}`
    await register(username, `${username}@example.com`, password)
    await useAuthStore.getState().login(username, password)
    return username
  })
  await p.getByRole('button', { name: '账户和设置', exact: true }).waitFor()
  // New users see an asynchronous introduction. Complete that real UI step first.
  await p.getByRole('button', { name: '稍后再说', exact: true }).click()
  return username
}
async function settings(p) {
  const introduction = p.getByRole('button', { name: '稍后再说', exact: true })
  if (await introduction.isVisible()) await introduction.click()
  await p.evaluate(async () => {
    const { useShell } = await import('/src/app/shell/shellStore.ts')
    window.__acceptanceShell = []
    useShell.subscribe(s => window.__acceptanceShell.push({ settingsOpen: s.settingsOpen, onboardingOpen: s.onboardingOpen, section: s.settingsSection }))
  })
  await p.getByRole('button', { name: '账户和设置', exact: true }).click()
  await p.getByRole('menuitem', { name: /^设置/ }).click()
  await p.getByRole('tab', { name: '已连接应用', exact: true }).click()
  await p.getByRole('radiogroup', { name: '同步聊天的记忆来源', exact: true }).waitFor()
}
async function selected(p, label) {
  await eventually(async () => await p.getByRole('radio', { name: new RegExp(label) }).getAttribute('aria-checked') === 'true', `Radio was not selected: ${label}`)
}

try {
  await reserveCheck(apiPort)
  await reserveCheck(uiPort)
  const uvicornArgs = ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(apiPort)]
  const apiServer = dockerBackend
    ? start('backend', 'docker', ['run', '--rm', '--name', backendContainer,
        '--label', 'mnemox.purpose=core-browser-acceptance', '--network', 'host',
        '--pids-limit', '256', '--memory', '1g', '--cpus', '1',
        '--mount', `type=bind,src=${backend},dst=${backend},readonly`,
        '--mount', `type=bind,src=${artifacts},dst=${artifacts}`,
        '--workdir', artifacts, ...Object.entries(childEnv).flatMap(([k,v]) => ['--env', `${k}=${v}`]),
        '--entrypoint', 'python', backendImage, ...uvicornArgs], repo, process.env)
    : start('backend', python, uvicornArgs, artifacts, childEnv)
  await waitReady(`${apiBase}/health`, apiServer)
  const uiServer = start('vite', process.execPath, ['--v8-pool-size=1', join(frontend, 'node_modules/vite/bin/vite.js'), '--host', '127.0.0.1', '--port', String(uiPort), '--strictPort'], frontend,
    { ...childEnv, NODE_OPTIONS: '--max-old-space-size=1536', MNEMOX_API_PROXY_TARGET: apiBase, MNEMOX_DEV_HOST: '127.0.0.1' })
  await waitReady(base, uiServer)
  browser = cdp ? await chromium.connectOverCDP(cdp) : await chromium.launch({ headless: true, args: ['--renderer-process-limit=2', '--num-raster-threads=1', '--disable-gpu'] })
  const owner = await browser.newContext({ viewport: { width: 1440, height: 1000 }, timezoneId: 'Asia/Shanghai' })
  contexts.push(owner)
  page = await owner.newPage()
  page.setDefaultTimeout(20_000)
  page.on('pageerror', error => browserErrors.push(error.message))
  page.on('response', response => { if (response.url().includes('/api/') && response.status() >= 500) serverErrors.push({ path: new URL(response.url()).pathname, status: response.status() }) })
  const username = await register(page)
  assert((await owner.cookies()).some(cookie => cookie.httpOnly), 'Authentication did not create an HttpOnly session')
  record('real-http-auth-and-session')

  await settings(page)
  await selected(page, '由 Mnemox 提炼')
  await page.getByRole('radio', { name: /由 ChatGPT 提供/ }).click()
  await selected(page, '由 ChatGPT 提供')
  assert.equal((await api(page, '/api/external-chat/settings')).memory_source, 'mcp')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await settings(page)
  await selected(page, '由 ChatGPT 提供')
  record('memory-source-ui-persists-after-reload')

  const otherContext = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
  contexts.push(otherContext)
  const other = await otherContext.newPage()
  await register(other)
  await settings(other)
  await selected(other, '由 Mnemox 提炼')
  assert.equal((await api(other, '/api/external-chat/settings')).memory_source, 'internal')
  assert.equal((await api(page, '/api/external-chat/settings')).memory_source, 'mcp')
  record('memory-source-isolated-between-accounts')
  await page.getByRole('radio', { name: /由 Mnemox 提炼/ }).click()
  await selected(page, '由 Mnemox 提炼')
  assert.equal((await api(page, '/api/external-chat/settings')).memory_source, 'internal')
  await page.screenshot({ path: join(artifacts, 'connections-desktop.png'), animations: 'disabled' })
  await page.getByRole('button', { name: '关闭设置', exact: true }).click()
  record('memory-source-switch-back-confirmed-on-server')

  const day = await page.evaluate(() => {
    const now = new Date()
    return `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,'0')}-${String(now.getDate()).padStart(2,'0')}`
  })
  const goal = await api(page, '/api/goals', 'POST', { title: '验收目标：理解矩阵' })
  const task = await api(page, `/api/goals/${goal.id}/tasks`, 'POST', { title: '验收任务：画一个矩阵', planned_date: day })
  const reflection = '验收复盘：我已经理解矩阵需要结合具体例子。保留这段自己的总结。'
  const saved = await api(page, `/api/plans/${day}`, 'PUT', { content: `## 今日复盘\n${reflection}`, expected_version: 0 })
  const draft = await api(page, `/api/plans/generate/${day}`, 'POST')
  assert.equal(draft.saved, false)
  assert.equal(draft.base_version, saved.version)
  assert(draft.content.includes(`<!-- task:${task.id}:v`), 'Draft lost stable task identity')
  assert.deepEqual(await api(page, `/api/plans/${day}`), saved, 'Generating a draft changed the saved reflection')
  record('plan-generation-is-draft-and-preserves-saved-reflection')

  await page.goto(`${base}/plans?date=${day}`, { waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: 'AI 排这一天', exact: true }).click()
  const taskButton = page.getByRole('button', { name: /验收任务：画一个矩阵/ })
  await taskButton.waitFor()
  await eventually(async () => {
    const current = await api(page, `/api/plans/${day}`)
    return current.content.includes(reflection) && current.content.includes(`<!-- task:${task.id}:v`)
  }, 'UI generation did not save task and preserve reflection')
  await taskButton.click()
  await eventually(async () => {
    const tasks = await api(page, `/api/goals/${goal.id}/tasks`)
    return tasks.find(row => row.id === task.id)?.status === 'completed'
  }, 'Plan checkbox did not update the real domain task')
  const completedPlan = await api(page, `/api/plans/${day}`)
  assert(completedPlan.content.includes(reflection))
  assert(completedPlan.content.includes(`<!-- task:${task.id}:v`))
  record('ui-merge-and-checkbox-write-through-to-stable-task')
  await api(page, `/api/plans/${day}`, 'PUT', { content: 'stale overwrite must fail', expected_version: saved.version }, 409)
  assert.deepEqual(await api(page, `/api/plans/${day}`), completedPlan)
  assert.equal((await api(other, `/api/plans/${day}`)).content, '')
  record('stale-plan-version-conflicts-and-other-account-sees-no-plan')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await eventually(async () => await page.getByRole('button', { name: /验收任务：画一个矩阵/ }).getAttribute('aria-pressed') === 'true', 'Completed checkbox did not survive reload')
  await page.screenshot({ path: join(artifacts, 'plans-desktop.png'), animations: 'disabled' })

  const fixtureArgs = [join(backend, 'scripts/seed_core_loop_acceptance.py'), '--username', username, '--run-dir', artifacts]
  const fixtureRun = dockerBackend
    ? await promisify(execFile)('docker', ['exec', backendContainer, 'python', ...fixtureArgs], { cwd: repo, env: { ...process.env, GOMAXPROCS: '1' }, timeout: 30_000 })
    : await promisify(execFile)(python, fixtureArgs, { cwd: artifacts, env: childEnv, timeout: 30_000 })
  const fixture = JSON.parse(fixtureRun.stdout.trim().split('\n').at(-1))
  await page.goto(`${base}/agent`, { waitUntil: 'domcontentloaded' })
  const nudge = page.locator('li').filter({ has: page.getByText(fixture.title, { exact: true }) })
  await nudge.getByRole('button', { name: '采纳建议', exact: true }).click()
  await nudge.getByRole('button', { name: '开始行动', exact: true }).click()
  await page.waitForURL(/coach_attempt=/)
  const attemptId = new URL(page.url()).searchParams.get('coach_attempt')
  assert(attemptId, 'UI action did not include the durable attempt ID')
  const retry = await api(page, `/api/coach/nudges/${fixture.nudge_id}/start`, 'POST')
  assert.equal(retry.attempt.id, attemptId)
  const before = (await api(page, `/api/coach/nudges/${fixture.nudge_id}/replay`)).understanding
  assert.equal(before.outcome_known, false)
  const startedAt = new Date(Date.now()-5*60_000).toISOString()
  const pomo = await api(page, '/api/pomodoro/start', 'POST', { duration: 5, task_name: '验收：矩阵图示', started_at: startedAt, coach_action_attempt_id: attemptId })
  const completion = { completed: true, actual_duration: 5, note: '验收：矩阵图示已完成', ended_at: new Date().toISOString() }
  await api(page, `/api/pomodoro/${pomo.id}/complete`, 'PUT', completion)
  await api(page, `/api/pomodoro/${pomo.id}/complete`, 'PUT', completion)
  const replay = (await api(page, `/api/coach/nudges/${fixture.nudge_id}/replay`)).understanding
  assert.equal(replay.outcome_known, true)
  assert.equal(replay.reassessments.length, 1, 'Repeated completion duplicated reassessment')
  assert.equal(replay.reassessments[0].source, 'domain_event')
  assert.equal(replay.hypotheses[0].generated_version, fixture.version)
  assert.equal(replay.hypotheses[0].current.verified, false, 'One completion must not prove mastery')
  assert(replay.hypotheses[0].current.version > fixture.version, 'New domain evidence did not produce a tracked revision')
  await api(other, `/api/coach/nudges/${fixture.nudge_id}/replay`, 'GET', undefined, 404)
  record('real-domain-completion-reassesses-once-with-provenance-and-isolation')
  await page.goto(`${base}/agent`, { waitUntil: 'domcontentloaded' })
  await page.locator('li').filter({ has: page.getByText(fixture.title, { exact: true }) }).getByRole('button', { name: '回放', exact: true }).click()
  const replayDialog = page.getByRole('dialog', { name: 'Coach 行动回放' })
  await replayDialog.getByRole('heading', { name: '建议与判断变化', exact: true }).waitFor()
  await replayDialog.getByText('记录了完成 · 来自学习记录', { exact: true }).waitFor()
  await replayDialog.getByText(/建议生成时 v/).waitFor()
  await replayDialog.getByText(/当前 v/).waitFor()
  await page.screenshot({ path: join(artifacts, 'coach-replay-desktop.png'), animations: 'disabled' })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: join(artifacts, 'coach-replay-mobile.png'), animations: 'disabled' })
  assert(await replayDialog.getByRole('link', { name: '查看阶段性理解、依据与纠正' }).isVisible())
  record('coach-replay-renders-generation-current-and-domain-feedback-on-desktop-mobile')
  assert.deepEqual(serverErrors, [], 'Unexpected server errors during acceptance')
  assert.deepEqual(browserErrors, [], 'Unexpected browser runtime errors during acceptance')
} catch (error) {
  failure = { name: error.name, message: error.message, stack: error.stack }
  if (page && !page.isClosed()) await writeFile(join(artifacts, 'failure-dom.txt'), JSON.stringify(await page.evaluate(() => ({ url: location.href, transitions: window.__acceptanceShell, text: document.body.innerText, dialogs: [...document.querySelectorAll('[role=dialog]')].map(x => x.outerHTML.slice(0,5500)), hidden: [...document.querySelectorAll('[aria-hidden=true]')].map(x=>({tag:x.tagName,id:x.id,role:x.getAttribute('role'),class:x.className})).slice(0,25) })), null, 2)).catch(() => {})
  if (page && !page.isClosed()) await page.screenshot({ path: join(artifacts, 'failure.png'), animations: 'disabled' }).catch(() => {})
  process.exitCode = 1
} finally {
  for (const context of contexts.reverse()) await context.close().catch(() => {})
  if (browser) await browser.close().catch(() => {})
  if (backendContainer) await promisify(execFile)('docker', ['rm', '--force', backendContainer], { env: { ...process.env, GOMAXPROCS: '1' }, timeout: 15_000 }).catch(() => {})
  for (const { child, output } of servers.reverse()) {
    if (child.pid && child.exitCode === null) {
      const target = process.platform === 'win32' ? child.pid : -child.pid
      try { process.kill(target, 'SIGTERM') } catch {}
      for (let i = 0; i < 30 && child.exitCode === null; i++) await delay(100)
      if (child.exitCode === null) { try { process.kill(target, 'SIGKILL') } catch {} }
    }
    output.end()
  }
  for (const name of ['acceptance.db', 'acceptance.db-wal', 'acceptance.db-shm', 'data']) {
    await rm(join(artifacts, name), { recursive: true, force: true }).catch(() => {})
  }
  const report = { ok: !failure, results, failure, browserErrors, serverErrors, artifacts,
    scope: 'Isolated SQLite, real HTTP/UI and controlled SQL fixture; no model quality or real ChatGPT OAuth claim.' }
  await writeFile(join(artifacts, 'result.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify(report, null, 2))
}
