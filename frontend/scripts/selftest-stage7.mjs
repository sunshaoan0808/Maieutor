// Stage 7 launch rehearsal: isolated real HTTP + Chromium. Never use production.
// MNEMOX_STAGE7_ALLOW_SYNTHETIC_WRITES=1 node frontend/scripts/selftest-stage7.mjs
// Starts its own SQLite backend/Vite; uses a disposable account and synthetic data.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createWriteStream, existsSync } from 'node:fs'
import { mkdir, mkdtemp, writeFile, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

if (process.env.MNEMOX_STAGE7_ALLOW_SYNTHETIC_WRITES !== '1') throw new Error('Explicit synthetic-write opt-in required')
for (const key of ['MNEMOX_E2E_BASE_URL', 'MNEMOX_CORE_E2E_BASE_URL', 'MNEMOX_STAGE7_BASE_URL']) {
  if (process.env[key]) throw new Error('External backend URLs are forbidden in this rehearsal')
}
const repo = resolve(fileURLToPath(new URL('../..', import.meta.url)))
const frontend = join(repo, 'frontend')
const backend = join(repo, 'backend')
const python = ['venv', '.venv'].map(x => join(backend, x, 'bin/python')).find(existsSync)
if (!python) throw new Error('Backend virtualenv not found')
process.env.PLAYWRIGHT_BROWSERS_PATH ||= join(repo, 'output/playwright-browsers')
const { chromium } = await import('playwright')
const artifactRoot = join(repo, 'output/stage7-browser')
await mkdir(artifactRoot, { recursive: true })
const artifacts = await mkdtemp(join(artifactRoot, 'run-'))
const workspace = await mkdtemp(join(tmpdir(), 'mx-stage7-db-'))
const browserErrors = [], apiErrors = [], passed = [], screenshots = [], children = []
let browser, page
const clock = () => new Date().toISOString()
const pass = item => { passed.push(item); console.log('PASS', item) }

async function freePort() {
  const srv = createServer()
  return await new Promise((res, rej) => {
    srv.once('error', rej)
    srv.listen(0, '127.0.0.1', () => {
      const port = srv.address().port
      srv.close(() => res(port))
    })
  })
}
const [apiPort, uiPort] = await Promise.all([freePort(), freePort()])
assert.notEqual(apiPort, uiPort)
const base = `http://127.0.0.1:${uiPort}`
const apiBase = `http://127.0.0.1:${apiPort}`
const env = Object.fromEntries(['PATH','HOME','USER','LANG'].filter(k => process.env[k]).map(k => [k,process.env[k]]))
Object.assign(env, {
  PYTHONPATH: backend, PYTHONUNBUFFERED: '1', ENVIRONMENT: 'test', DEBUG: 'false',
  DATABASE_URL: `sqlite+aiosqlite:///${join(workspace,'stage7.db')}`,
  MNEMOX_DATA_DIR: join(workspace,'data'), SECRET_KEY: 'only-stage7-disposable-test-secret-and-not-for-production',
  RAG_ENABLED: 'false', MCP_ENABLED: 'true', PUBLIC_BASE_URL: 'https://stage7.example.invalid',
  RATE_LIMIT_ENABLED: 'false', OUTBOX_WORKER_ENABLED: 'false', AGENT_RUNTIME_SCHEDULER_ENABLED: 'false',
  KNOWLEDGE_V2_ENABLED: 'false', KNOWLEDGE_LLM_EXTRACTION_ENABLED: 'false',
  GRAPH_BACKEND: 'sql', NEO4J_GRAPH_ENABLED: 'false', GRAPHITI_EPISODES_ENABLED: 'false',
  CORS_ORIGINS: JSON.stringify([base]),
  OMP_NUM_THREADS: '1', OPENBLAS_NUM_THREADS: '1', TOKENIZERS_PARALLELISM: 'false',
  RAYON_NUM_THREADS: '1', GOMAXPROCS: '1', UV_THREADPOOL_SIZE: '1',
})
function launch(name, cmd, args, cwd, overrides = {}) {
  const output = createWriteStream(join(artifacts, `${name}.log`), { flags: 'wx' })
  const child = spawn(cmd, args, { cwd, env: { ...env, ...overrides }, detached: true, stdio: ['ignore','pipe','pipe'] })
  child.stdout.pipe(output, {end:false})
  child.stderr.pipe(output, {end:false})
  children.push({child, output})
  return child
}
async function ready(url, child) {
  for (let i = 0; i < 100; i++) {
    if (child.exitCode !== null) throw new Error(`Child service exited (${child.exitCode})`)
    try { const res = await fetch(url, { signal: AbortSignal.timeout(1400) }); if (res.ok) return } catch {}
    await new Promise(resolve => setTimeout(resolve, 500))
  }
  throw new Error('Disposable service not ready')
}
async function openSettings(section = 'connections') {
  await page.evaluate(async section => {
    const { useShell } = await import('/src/app/shell/shellStore.ts')
    useShell.getState().openSettings(section)
  }, section)
}
async function closeSettings() {
  await page.evaluate(async () => {
    const { useShell } = await import('/src/app/shell/shellStore.ts')
    useShell.getState().closeSettings()
  })
}
async function rpc(name, token, args = {}, headers = {}) {
  const response = await fetch(`${apiBase}/api/mcp`, {
    method: 'POST',
    headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json',
      'Accept': 'application/json, text/event-stream', ...headers },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name, arguments: args, _meta: {'openai/session':'dsh:stage7-isolated'} } }),
    signal: AbortSignal.timeout(10000),
  })
  if (response.status !== 200) return {status:response.status}
  const body = await response.json()
  const result = body?.result
  return { status: response.status, error: result?.isError,
    payload: result?.isError ? undefined : JSON.parse(result.content[0].text) }
}
async function shot(label) {
  await page.screenshot({ path: join(artifacts, `${label}.png`), animations: 'disabled', fullPage:true })
  screenshots.push(label)
}
try {
  const apiProcess = launch('backend', python, ['-m','uvicorn','app.main:app','--host','127.0.0.1','--port',String(apiPort)], backend)
  await ready(apiBase + '/health', apiProcess)
  const viteProcess = launch('vite', process.execPath, [join(frontend,'node_modules/vite/bin/vite.js'), '--host','127.0.0.1','--port',String(uiPort),'--strictPort'], frontend,
    { MNEMOX_API_PROXY_TARGET: apiBase, MNEMOX_DEV_HOST: '127.0.0.1', NODE_OPTIONS: '--max-old-space-size=1536' })
  await ready(base, viteProcess)
  browser = await chromium.launch({headless:true,args:['--renderer-process-limit=2','--num-raster-threads=1','--disable-gpu','--no-sandbox']})
  const context = await browser.newContext({viewport:{width:1440,height:900},timezoneId:'Asia/Shanghai'})
  page = await context.newPage()
  page.setDefaultTimeout(15000)
  page.on('pageerror', err => browserErrors.push(err.message.slice(0,180)))
  page.on('response', resp => {
    if (new URL(resp.url()).pathname.startsWith('/api/') && resp.status() >= 500) apiErrors.push(resp.status())
  })
  await page.goto(base + '/login', {waitUntil:'domcontentloaded'})
  await page.evaluate(async () => {
    const { register } = await import('/src/services/authApi.ts')
    const { useAuthStore } = await import('/src/stores/authStore.ts')
    const username = `s7_${crypto.randomUUID().slice(0,8)}`
    const password = 'Synthetic-only-' + crypto.randomUUID()
    await register(username, username + '@example.com', password)
    await useAuthStore.getState().login(username, password)
  })
  await page.getByRole('button', {name:'账户和设置',exact:true}).waitFor()
  await page.evaluate(async () => {
    const { useShell } = await import('/src/app/shell/shellStore.ts')
    useShell.getState().setOnboardingOpen(false)
  })
  pass('isolated-login-and-authenticated-shell')

  // M0/M2: Same visual shell, different user goals and conservative evidence.
  // All synthetic accounts/goals live in this throwaway SQLite database.
  await page.goto(base + '/roadmap', { waitUntil: 'domcontentloaded' })
  await page.getByRole('heading', { name: '学习路线图', exact: true }).waitFor()
  await page.getByText('AI 应用开发 / Agent / RAG', { exact: true }).waitFor()
  assert((await page.locator('body').innerText()).includes('待诊断'))
  assert((await page.locator('body').innerText()).includes('有充分掌握证据的必修节点'))
  await shot('roadmap-1440-empty-evidence')
  pass('roadmap-visible-from-primary-navigation-with-honest-unknowns')

  const roadmapGoals = await page.evaluate(async () => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    const make = title => apiFetch('/api/goals', {
      method: 'POST', body: JSON.stringify({ title }),
    })
    const ai = await make('AI Agent 应用开发')
    const english = await make('英语听说基础')
    return { ai: ai.id, english: english.id }
  })
  await page.goto(base + '/roadmap?view=goal:' + roadmapGoals.english, { waitUntil: 'domcontentloaded' })
  await page.getByText('英语学习与表达', { exact: true }).waitFor()
  await page.getByText('基础句型与语法', { exact: true }).waitFor()
  assert(!(await page.locator('body').innerText()).includes('Tool Calling / Schema 校验'))
  await shot('roadmap-1440-english')
  pass('roadmap-different-goal-produces-different-nodes')

  await page.goto(base + '/roadmap?view=goal:' + roadmapGoals.ai, { waitUntil: 'domcontentloaded' })
  await page.getByText('AI 应用开发 / Agent / RAG', { exact: true }).waitFor()
  const currentRoadmap = await page.evaluate(async () => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    return apiFetch('/api/learning-roadmaps/current?direction_key=auto')
  })
  assert.equal(currentRoadmap.goal?.id, roadmapGoals.english)
  const savedPath = page.url()
  await page.reload({ waitUntil: 'domcontentloaded' })
  assert.equal(page.url(), savedPath)
  await page.getByText('AI 应用开发 / Agent / RAG', { exact: true }).waitFor()
  pass('roadmap-goal-query-persists-through-page-reload')

  await page.setViewportSize({width:390,height:844})
  await shot('roadmap-390-zh')
  const roadmapOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  assert(roadmapOverflow <= 5, 'Roadmap caused horizontal overflow: ' + roadmapOverflow)
  pass('roadmap-mobile-390-no-horizontal-overflow')
  await page.setViewportSize({width:1440,height:900})

  // Stage A: diagnostic -> validated draft -> explicit confirmation. The answer
  // is deliberately "不知道" so this browser test never calls a paid model.
  await page.getByRole('button', {name:'AI 摸底并确认路线', exact:true}).click()
  await page.getByText('默认保持当前方向。只有你主动选择其他方向，确认草案时才会修改长期方向。', {exact:true}).waitFor()
  await page.getByRole('button', {name:'开始摸底', exact:true}).click()
  await page.getByRole('region', {name:'摸底对话'}).waitFor()
  const diagnosticBox = page.getByRole('region', {name:'摸底对话'})
  await diagnosticBox.locator('textarea').fill('不知道')
  await diagnosticBox.getByRole('button', {name:'提交回答', exact:true}).click()
  await diagnosticBox.getByText('本题暴露了一个学习缺口', {exact:true}).waitFor()
  assert((await diagnosticBox.textContent()).includes('不能单次认证'))
  pass('roadmap-stage-a-diagnostic-answer-is-audited-without-fake-mastery')

  await diagnosticBox.getByRole('button', {name:'结束摸底并生成草案', exact:true}).click()
  const draftPreview = page.getByRole('region', {name:'路线草案预览'})
  await draftPreview.waitFor()
  await draftPreview.getByText('学习方向不变', {exact:true}).waitFor()
  assert((await draftPreview.textContent()).includes('AI 路线说明'))
  const draftSnapshot = await page.evaluate(async goalId => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    const route = await apiFetch('/api/learning-roadmaps/current?goal_id=' + goalId)
    const tasks = await apiFetch('/api/goals/' + goalId + '/tasks')
    return {route, tasks}
  }, roadmapGoals.ai)
  assert.equal(draftSnapshot.route.confirmed, false)
  assert.equal(Array.isArray(draftSnapshot.tasks), true)
  assert.equal(draftSnapshot.tasks.length, 0)
  pass('roadmap-stage-a-draft-does-not-create-tasks-or-confirm-itself')

  await draftPreview.getByRole('button', {name:'确认并保存正式路线', exact:true}).click()
  await page.getByText(/已确认路线 · v1|已确认路线 v1/).waitFor()
  await page.getByText('方向已冻结；新证据只更新节点状态', {exact:true}).waitFor()
  const confirmedRoadmap = await page.evaluate(async goalId => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    return apiFetch('/api/learning-roadmaps/current?goal_id=' + goalId)
  }, roadmapGoals.ai)
  assert.equal(confirmedRoadmap.confirmed, true)
  assert.equal(confirmedRoadmap.direction.key, 'ai_application')
  assert.equal(confirmedRoadmap.active_version.version, 1)
  assert.equal(confirmedRoadmap.active_version.auto_shift_unlocked, false)
  await shot('roadmap-stage-a-confirmed-1440')
  pass('roadmap-stage-a-confirmation-freezes-direction-with-version')

  await page.setViewportSize({width:390,height:844})
  await shot('roadmap-stage-a-confirmed-390')
  const stageAOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  assert(stageAOverflow <= 5, 'Confirmed Stage A roadmap caused horizontal overflow: ' + stageAOverflow)
  pass('roadmap-stage-a-confirmed-mobile-no-overflow')
  await page.setViewportSize({width:1440,height:900})


  // Stage B: default budget + one-day override -> preview -> explicit task write.
  const execution = page.getByRole('region', {name:'自适应执行计划'})
  await execution.waitFor()
  await execution.getByText('今日预算', {exact:true}).waitFor()
  const stageBBefore = await page.evaluate(async goalId => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    const availability = await apiFetch('/api/goals/' + goalId + '/availability')
    const plan = await apiFetch('/api/goals/' + goalId + '/adaptive-plan?days=7')
    const tasks = await apiFetch('/api/goals/' + goalId + '/tasks')
    await apiFetch('/api/goals/' + goalId + '/availability', {
      method:'PUT',
      body:JSON.stringify({
        time_zone:'Asia/Shanghai',
        default_minutes:120,
        weekday_minutes:{},
        auto_shift_unlocked:false,
        expected_revision:availability.revision,
      }),
    })
    await apiFetch('/api/goals/' + goalId + '/availability/dates/' + plan.from, {
      method:'PUT',
      body:JSON.stringify({available_minutes:60, expected_revision:0}),
    })
    const afterAvailability = await apiFetch('/api/goals/' + goalId + '/availability')
    const afterPlan = await apiFetch('/api/goals/' + goalId + '/adaptive-plan?days=7')
    return {beforeTasks:tasks, availability:afterAvailability, plan:afterPlan}
  }, roadmapGoals.ai)
  assert.equal(stageBBefore.beforeTasks.length, 0, 'Stage B preview must not create tasks')
  assert.equal(stageBBefore.availability.default_minutes, 120)
  assert.equal(stageBBefore.plan.daily[0].capacity_minutes, 60)
  assert.equal(stageBBefore.plan.daily[1].capacity_minutes, 120)
  pass('roadmap-stage-b-day-override-does-not-rewrite-default-budget')

  await execution.getByRole('button', {name:'刷新计划', exact:true}).click()
  await page.waitForFunction(() => {
    const region = document.querySelector('[aria-label="自适应执行计划"]')
    return region && region.textContent?.includes('60')
  })
  assert((await execution.textContent()).includes('时间只影响排程'))
  pass('roadmap-stage-b-preview-is-visible-without-completion-or-mastery-claims')

  await execution.getByRole('button', {name:'确认 7 天计划并启用', exact:true}).click()
  await execution.getByText('自适应日程已启用', {exact:true}).waitFor()
  const stageBAfter = await page.evaluate(async goalId => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    const availability = await apiFetch('/api/goals/' + goalId + '/availability')
    const tasks = await apiFetch('/api/goals/' + goalId + '/tasks')
    return {availability,tasks}
  }, roadmapGoals.ai)
  assert.equal(stageBAfter.availability.planning_mode, 'adaptive')
  assert(stageBAfter.tasks.length > 0, 'Stage B confirmation should create planner-owned roadmap tasks')
  assert(stageBAfter.tasks.every(task => task.planner_origin === 'roadmap'))
  assert(stageBAfter.tasks.every(task => task.status === 'pending'))
  pass('roadmap-stage-b-explicit-confirmation-creates-only-pending-planner-tasks')

  await shot('roadmap-stage-b-adaptive-1440')
  await page.setViewportSize({width:390,height:844})
  await shot('roadmap-stage-b-adaptive-390')
  const stageBOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  assert(stageBOverflow <= 5, 'Stage B roadmap caused horizontal overflow: ' + stageBOverflow)
  pass('roadmap-stage-b-adaptive-mobile-no-overflow')
  await page.setViewportSize({width:1440,height:900})

  // Regression: focus must be directly reachable without opening a Plan hub.
  const directFocus = page.getByRole('navigation', {name:'页面'}).getByRole('button',{name:'番茄钟',exact:true})
  await directFocus.click()
  await page.waitForURL('**/pomodoro')
  assert.equal(await page.getByRole('button',{name:'番茄钟',exact:true}).count() >= 1,true)
  pass('focus-is-visible-as-a-primary-navigation-action')

  // Reproduce the exact legacy structures from the memory screenshot in a
  // disposable account. Never write sample data into the production database.
  await page.evaluate(async () => {
    const {apiFetch} = await import('/src/services/apiClient.ts')
    const create = (memory_key, memory_value, category) => apiFetch('/api/memory/memories', {
      method:'POST', body:JSON.stringify({memory_key,memory_value,category,confidence:0.75}),
    })
    await create('agent_recent_learning_activity',
      '最近新增 6 条学习事件，最常见事件是 coach.nudge.created（3 次）。','pattern')
    await create('agent_dominant_learning_category', '近期学习行为以 interaction 类为主。','pattern')
    await create('agent_time_investment_pattern',
      '本批事件实际时长以 pomodoro.interrupted 最多，共 10.9 分钟。','pattern')
    await create('agent_feedback_synthetic',JSON.stringify({
      action_id:'make_today_minimum_plan',outcome:'accepted',
      notes:'已创建任务：完成今日最小行动',recorded_at:'2026-11-13T23:30:29Z',
    }),'agent_feedback')
    await create('learner_real_goal','我正在学习 RAG 与 Agent。','goal')
  })
  await page.goto(base+'/memory',{waitUntil:'domcontentloaded'})
  await page.getByText('我正在学习 RAG 与 Agent。',{exact:true}).waitFor()
  await page.getByText(/对教练建议「制定今日最小行动计划」的反馈：已采纳/).waitFor()
  assert.equal(await page.getByText(/coach\.nudge\.created|pomodoro\.interrupted|"action_id"/).count(),0)
  await shot('memory-1440-zh-readable')
  pass('memory-hides-telemetry-and-formats-structured-feedback')

  // A learner with no confirmed source must still SEE the practice entry;
  // the UI explains what evidence is missing instead of silently hiding P0.
  await page.goto(base + '/agent', { waitUntil: 'domcontentloaded' })
  const emptyPractice = page.getByRole('region', { name: '知识关联练习' })
  await emptyPractice.waitFor()
  await page.getByRole('textbox', { name: '要联想的学习内容' }).fill('尚未连接的知识概念')
  await emptyPractice.getByRole('button', { name: '基于当前内容生成一条' }).click()
  await emptyPractice.getByText(/没有找到带有学习来源的已确认先修关系/).waitFor()
  assert.equal(await emptyPractice.getByRole('button', { name: '查看知识图谱' }).count(), 1)
  assert.equal(await emptyPractice.getByRole('button', { name: '打开学习笔记' }).count(), 1)
  pass('connection-p0-visible-even-when-no-evidence')

  // P0: user-owned confirmed prerequisite AND note evidence are required.
  // Both the negative gate and full learner flow use only this disposable DB.
  const connectionSeed = await page.evaluate(async () => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    const post = (url, body) => apiFetch(url, { method: 'POST', body: JSON.stringify(body) })
    const prior = await post('/api/concepts', { name: '条件概率' })
    const target = await post('/api/concepts', { name: '贝叶斯定理' })
    const edge = await post('/api/concepts/edges', {
      from_concept_id: prior.id, to_concept_id: target.id, edge_type: 'prerequisite_of',
    })
    const missing = await post('/api/concepts/connection-practice/start', {
      text: '贝叶斯定理', mode: 'cloze',
    })
    const note = await post('/api/notes', {
      title: '条件概率先修笔记', content: '条件概率是理解贝叶斯定理的基础知识。',
    })
    const verified = await post('/api/concepts/connection-practice/start', {
      text: '贝叶斯定理', mode: 'cloze',
    })
    return { edge, missing, verified, note_id: note.id }
  })
  assert.equal(connectionSeed.missing.available, false, 'An ungrounded edge must not produce an exercise')
  assert.equal(connectionSeed.verified.available, true, 'Owned note evidence must unlock the confirmed prerequisite')
  assert.equal(connectionSeed.verified.edge_id, connectionSeed.edge.id)
  assert(connectionSeed.verified.evidence.some(e => e.kind === 'note' && e.id === connectionSeed.note_id))
  pass('connection-p0-gated-by-confirmed-owned-sources')

  await page.goto(base + '/agent', { waitUntil: 'domcontentloaded' })
  const recallInput = page.getByRole('textbox', { name: '要联想的学习内容' })
  await recallInput.waitFor()
  await recallInput.fill('贝叶斯定理')
  await page.getByRole('button', { name: '查找关联', exact: true }).click()
  const practice = page.getByRole('region', { name: '知识关联练习' })
  await practice.waitFor()
  await practice.getByRole('button', { name: '填空回忆' }).click()
  await practice.getByRole('button', { name: '基于当前内容生成一条' }).click()
  await practice.getByRole('textbox', { name: '你的关联解释' }).fill('条件概率')
  await practice.getByRole('button', { name: '只对照参考答案' }).click()
  await practice.getByRole('status').getByText('本次回答符合关系依据').waitFor()
  assert((await practice.textContent()).includes('先修笔记'))
  assert((await practice.textContent()).includes('这不是对概念掌握度'))
  await shot('connection-p0-1440-zh-answered')
  pass('connection-p0-browser-answered-without-mastery-inflation')
  const undoResponse = page.waitForResponse(response =>
    response.url().includes('/api/concepts/connection-practice/attempts/') &&
    response.request().method() === 'DELETE',
  )
  await practice.getByRole('button', { name: '撤销本次记录' }).click()
  const undone = await undoResponse
  assert.equal(undone.status(), 200)
  assert.equal((await undone.json()).revoked, true)
  await practice.getByRole('status').waitFor({ state: 'detached' })
  pass('connection-p0-browser-undo')

  await page.setViewportSize({ width: 390, height: 844 })
  await shot('connection-p0-390-zh')
  pass('connection-p0-mobile-layout')
  await page.setViewportSize({ width: 1440, height: 900 })

  // Stage B legitimately created tasks for the first synthetic user. Switch to a
  // fresh browser context before MCP emptiness checks so IndexedDB/localStorage
  // and server data both preserve the older regression's no-evidence precondition.
  const mcpContext = await browser.newContext({viewport:{width:1440,height:900},timezoneId:'Asia/Shanghai'})
  page = await mcpContext.newPage()
  page.setDefaultTimeout(15000)
  page.on('pageerror', err => browserErrors.push(err.message.slice(0,180)))
  page.on('response', resp => {
    if (new URL(resp.url()).pathname.startsWith('/api/') && resp.status() >= 500) apiErrors.push(resp.status())
  })
  await page.goto(base + '/login', {waitUntil:'domcontentloaded'})
  await page.evaluate(async () => {
    const { register } = await import('/src/services/authApi.ts')
    const { useAuthStore } = await import('/src/stores/authStore.ts')
    const username = `s7_mcp_${crypto.randomUUID().slice(0,8)}`
    const password = 'Synthetic-only-' + crypto.randomUUID()
    await register(username, username + '@example.com', password)
    await useAuthStore.getState().login(username, password)
  })
  await page.getByRole('button', {name:'账户和设置',exact:true}).waitFor()
  await page.evaluate(async () => {
    const { useShell } = await import('/src/app/shell/shellStore.ts')
    useShell.getState().setOnboardingOpen(false)
  })

  await openSettings('connections')
  await page.getByText('连接令牌（通用 MCP 客户端）', {exact:true}).waitFor()
  await page.getByRole('button',{name:'创建连接令牌'}).click()
  // The list also shows a harmless prefix hint. Only the one-time modal
  // secret element contains the complete key; never confuse those two codes.
  const secretEl = page.locator('code[class*="tokenSecret"]').first()
  await secretEl.waitFor()
  const secret = (await secretEl.textContent())?.trim()
  assert(secret?.startsWith('mxp_') && secret.length > 30)
  await page.getByRole('button',{name:'已保存',exact:true}).click()
  assert.equal(await page.getByText(secret,{exact:true}).count(),0,'One-time token must disappear')
  await shot('connections-1440-zh-active')
  pass('token-created-once-and-not-redisplayed')

  const empty = await rpc('get_today_brief',secret)
  assert.equal(empty.status,200)
  assert.equal(empty.error,false)
  assert.equal(empty.payload.has_evidence,false)
  const due = await rpc('get_due_reviews',secret)
  assert.equal(due.status,200)
  assert.equal(due.error,false)
  assert.equal(typeof due.payload.count,'number')
  pass('real-mcp-empty-evidence-and-due-review-response')

  await page.evaluate(async () => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    const goal = await apiFetch('/api/goals',{method:'POST',body:JSON.stringify({title:'Stage7 isolated learning goal'})})
    const now = new Date()
    const today = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,'0')}-${String(now.getDate()).padStart(2,'0')}`
    await apiFetch(`/api/goals/${goal.id}/tasks`,{method:'POST',body:JSON.stringify({title:'Stage7 Tool Calling practice',planned_date:today})})
  })
  const brief = await rpc('get_today_brief',secret)
  assert.equal(brief.payload?.has_evidence,true)
  assert(brief.payload?.card?.includes('Tool Calling'))
  assert(brief.payload?.source_refs?.some(source => source.startsWith('task:')))
  pass('real-mcp-study-card-grounded-in-owned-task')

  const blocked = await rpc('sync_conversation',secret,{turns:[{user:'Synthetic Q',assistant:'Synthetic A'}]}, {'X-Mnemox-Read-Only':'1'})
  assert.equal(blocked.status,200)
  assert.equal(blocked.error,true)
  pass('model-facing-mcp-sync-is-denied')

  const t1 = {user:'Synthetic learning question one',assistant:'Synthetic answer one'}
  const t2 = {user:'Synthetic learning question two',assistant:'Synthetic answer two'}
  const first = await rpc('sync_conversation',secret,{turns:[t1]})
  assert.equal(first.payload?.continuity,'verified')
  assert.equal(first.payload?.appended_turns,1)
  const second = await rpc('sync_conversation',secret,{turns:[t1,t2]})
  assert.equal(second.payload?.continuity,'verified')
  assert.equal(second.payload?.matched_turns,1)
  assert.equal(second.payload?.appended_turns,1)
  const duplicate = await rpc('sync_conversation',secret,{turns:[t1,t2]})
  assert.equal(duplicate.payload?.appended_turns,0)
  pass('actual-mcp-sync-anchor-and-idempotent-replay')

  await page.setViewportSize({width:390,height:844})
  await shot('connections-390-zh-active')
  pass('mobile-390-zh-token-layout')
  await page.getByRole('button',{name:'撤销',exact:true}).first().click()
  await page.getByRole('button',{name:'撤销令牌',exact:true}).click()
  await page.getByText('已撤销',{exact:true}).first().waitFor()
  const after = await rpc('get_due_reviews',secret)
  assert.equal(after.status,401)
  pass('ui-revocation-immediately-blocks-next-mcp-request')

  await closeSettings()
  await page.evaluate(async () => {
    const { apiFetch } = await import('/src/services/apiClient.ts')
    await apiFetch('/api/auth/locale',{method:'PUT',body:JSON.stringify({locale:'en-US'})})
    localStorage.setItem('mx_locale','en-US')
  })
  await page.reload({waitUntil:'domcontentloaded'})
  await openSettings('connections')
  await page.getByText('Connection tokens (MCP clients)',{exact:true}).waitFor()
  await shot('connections-390-en-revoked')
  await page.setViewportSize({width:1440,height:900})
  await shot('connections-1440-en-revoked')
  pass('bilingual-390-and-1440-layout-screenshots')

  await closeSettings()
  await page.goto(base + '/today',{waitUntil:'domcontentloaded'})
  await page.getByRole('button',{name:'Learning route · Next step'}).waitFor()
  pass('today-page-exposes-next-roadmap-action')
  await shot('today-1440-en')
  await page.goto(base + '/memory?tab=journal',{waitUntil:'domcontentloaded'})
  await shot('journal-1440-en')
  pass('today-and-journal-views-load-in-isolation')

  assert.equal(browserErrors.length,0,'Unexpected browser JS errors')
  assert.equal(apiErrors.length,0,'Unexpected server 5xx')
  await writeFile(join(artifacts,'summary.json'),JSON.stringify({time:clock(),passed,browserErrors,apiErrors,screenshots,scope:'isolated/never-production'},null,2))
  console.log(`STAGE7_BROWSER_PASS ${passed.length} checkpoints; screenshots in ${artifacts}`)
} catch (err) {
  await writeFile(join(artifacts,'failure.json'),JSON.stringify({time:clock(),passed,error:String(err?.message||err).slice(0,900),browserErrors,apiErrors},null,2))
  if (page && !page.isClosed()) {
    // A failure can happen while the once-only token dialog is open. Never
    // save its raw bearer value into a diagnostic screenshot.
    await page.evaluate(() => document.querySelectorAll('code[class*="tokenSecret"]').forEach(el => {el.textContent='[REDACTED]'})).catch(()=>{})
    await page.screenshot({path:join(artifacts,'failure.png'),animations:'disabled'}).catch(()=>{})
  }
  throw err
} finally {
  if (browser) await browser.close().catch(()=>{})
  for (const {child,output} of children.reverse()) {
    if (child.pid && child.exitCode === null) {
      try {process.kill(-child.pid,'SIGTERM')} catch {}
      await new Promise(resolve => setTimeout(resolve,500))
      if (child.exitCode === null) {try {process.kill(-child.pid,'SIGKILL')} catch {}}
    }
    output.end()
  }
  await rm(workspace,{recursive:true,force:true})
  console.log('Disposable DB removed; screenshot directory:',artifacts)
}
