// bash scripts/qa_v21_isolated_browser.sh cross-model
// Real local chat/SSE and bank exercise, no model. Only the first answer's return trip is interrupted.
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { basename, isAbsolute } from 'node:path'
import { chromium } from 'playwright'

const origin = process.env.MNEMOX_QA_BASE_URL
const work = process.env.MNEMOX_QA_BROWSER_DIR
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin ?? '') || !work || work !== process.env.TMPDIR
    || !isAbsolute(work) || !/^mnemox-v21-browser-\w{8}$/.test(basename(work))
    || !existsSync(`${work}/browser.db`)) throw Error('Requires the disposable cross-model fixture')

const prompt = '请给我一道本章单选题'
const stem = '下列哪个数是质数？'
const chat = '/api/chat/send'
const submit = '/api/coach/question-sets/submit'
const generate = '/api/anki/cards/ai-generate'
const button = (scope, name) => scope.getByRole('button', { name, exact: true })
const errors = []
const browser = await chromium.launch({
  headless: true,
  executablePath: [chromium.executablePath(), '/usr/bin/chromium', '/usr/bin/chromium-browser'].find(existsSync),
  args: ['--disable-dev-shm-usage', '--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
})
let page

async function postAndWait(scope, label, path) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url() === origin + path && r.request().method() === 'POST'),
    button(scope, label).click(),
  ])
  return response
}

async function openConversation(context) {
  page = await context.newPage()
  page.on('pageerror', error => errors.push(error.message))
  const [response] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/conversations/41' && r.request().method() === 'GET'),
    page.goto(origin + '/conversations/41'),
  ])
  assert.equal(response.status(), 200)
  const detail = await response.json()
  assert.deepEqual([detail.material_id, detail.chapter_id], [11, 21])
  return detail.messages
}

async function singleCard() {
  const card = page.getByRole('region', { name: '随堂练习', exact: true })
  const group = card.getByRole('radiogroup', { name: `1. ${stem}`, exact: true })
  await group.waitFor()
  assert.equal(await page.locator('[data-prompt-id]').count(), 1)
  assert.equal(await group.getByRole('radio').count(), 3)
  for (const name of ['4', '5', '6']) await group.getByRole('radio', { name, exact: true }).waitFor()
  return { card, five: group.getByRole('radio', { name: '5', exact: true }), send: button(card, '提交回答') }
}

async function sendQuestion() {
  await page.locator('#mnemox-chat-input').fill(prompt)
  const response = await postAndWait(page, '发送', chat)
  assert.equal(response.status(), 200)
  assert.match(response.headers()['content-type'], /^text\/event-stream/)
  const body = response.request().postDataJSON()
  assert.equal(body.message, prompt)
  assert.equal(body.conversation_id, 41)
  assert.equal(body.web_search_enabled, false)
  const frames = (await response.text()).split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5).trim())
  assert.equal(frames.pop(), '[DONE]')
  const events = frames.map(frame => JSON.parse(frame))
  assert.equal(events.at(-1).type, 'run_completed')
  const created = events.filter(e => e.type === 'ui_block_created')
  assert.equal(created.length, 1, JSON.stringify(events))
  assert.equal(created[0].kind, 'question_set')
  assert.equal(created[0].turn_id, body.turn_id)
  assert.equal(created[0].conversation_id, 41)
  assert.ok(created[0].block_id && created[0].message_id)
  return created[0]
}

async function answerWithLostReceipt(event) {
  const { card, five, send } = await singleCard()
  assert(await send.isDisabled())
  assert.doesNotMatch(await page.locator('body').innerText(), /答案[是为：:]?\s*[B5]|5 的正因数只有/)
  await five.click()
  assert(await five.isChecked())
  await card.screenshot({ path: `${work}/question.png`, animations: 'disabled' })
  console.log('PASS one live SSE question_set and one interactive prime question before any reload')

  // Drop the response only after the real API has finished writing. Retry through the same button.
  let first
  await page.route(origin + submit, async route => {
    const response = await route.fetch()
    first = { status: response.status(), data: await response.json(), body: route.request().postDataJSON() }
    await route.abort('connectionreset')
  }, { times: 1 })
  await send.click()
  await card.getByRole('alert').filter({ hasText: '提交未完成' }).waitFor()
  assert.equal(first.status, 200)
  assert.equal(first.data.committed_count, 1)
  assert.equal(first.data.results[0].idempotent_replay, false)
  assert(await five.isChecked())
  assert.equal(await card.locator('[data-question-feedback]').count(), 0)
  const retry = await postAndWait(card, '提交回答', submit)
  assert.equal(retry.status(), 200)
  assert.deepEqual(retry.request().postDataJSON(), first.body)
  assert.equal(first.body.items[0].answer_text, 'B. 5')
  const data = await retry.json()
  assert.equal(data.block_id, event.block_id)
  assert.equal(data.message_id, event.message_id)
  assert.equal(data.committed_count, 1)
  assert.equal(data.results.length, 1)
  const result = data.results[0]
  assert.deepEqual(result, { ...first.data.results[0], idempotent_replay: true })
  assert.equal(result.attempt_id, first.body.items[0].attempt_id)
  assert.equal(result.route, 'l1_coach_feedback')
  assert.equal(result.l2_credited, false)
  assert.equal(result.schedule_updated, false)
  assert.match(result.feedback_text, /B\. 5/)
  assert.match(result.feedback_text, /5 的正因数只有 1 和 5/)
  await card.locator('[data-question-feedback]').filter({ hasText: result.feedback_text }).waitFor()
  assert.equal(await card.getByRole('alert').count(), 0)
  assert(await send.isDisabled())
  console.log('PASS lost receipt: choice retained, retry returned the same saved attempt and feedback')
  return result
}

async function verifyReopen(context, event, result) {
  // Closing the tab discards sessionStorage. Verify the actual history response used by the new tab.
  await page.close()
  const messages = await openConversation(context)
  assert.deepEqual(messages.map(m => m.role), ['user', 'assistant'])
  assert.equal(messages[0].content, prompt)
  const reply = messages[1]
  assert.equal(reply.id, event.message_id)
  assert.equal(reply.status, 'completed')
  assert.equal(reply.ui_blocks.length, 1)
  const block = reply.ui_blocks[0]
  assert.equal(block.block_id, event.block_id)
  assert.equal(block.action, 'submit_inline')
  assert.equal(block.questions.length, 1)
  const [question] = block.questions
  assert.equal(question.format, 'single_choice')
  assert.equal(question.binding_kind, 'summary_cited')
  assert.deepEqual(question.options, ['4', '5', '6'])
  assert.deepEqual(block.source_refs.map(r => [r.material_id, r.chapter_id, r.question_id]), [[11, 21, 31]])
  assert.deepEqual(block.saved_practice, [{ question_id: question.id, attempt_id: result.attempt_id,
    answer: 'B. 5', feedback_text: result.feedback_text }])
  const { card, five, send } = await singleCard()
  await card.locator('[data-question-feedback]').filter({ hasText: result.feedback_text }).waitFor()
  assert(await five.isChecked())
  assert(await send.isDisabled())
  await card.screenshot({ path: `${work}/reopened.png`, animations: 'disabled' })
  console.log('PASS fresh tab restored one bank card, original selection and feedback without resubmission')
  const desktop = page.viewportSize()
  await page.setViewportSize({ width: 390, height: 844 })
  const feedback = card.locator('[data-question-feedback]')
  await feedback.scrollIntoViewIfNeeded()
  for (const el of [card, feedback, send]) {
    const bounds = await el.boundingBox()
    assert(bounds && bounds.x >= -1 && bounds.x + bounds.width <= 391, 'question card overflows narrow screen')
    assert(await el.evaluate(node => node.scrollWidth <= node.clientWidth + 1), 'question content clipped')
  }
  assert(await five.isChecked() && await send.isDisabled())
  await card.screenshot({ path: `${work}/narrow-reopened.png`, animations: 'disabled' })
  await page.setViewportSize(desktop)
  console.log('PASS 390px: restored choice, controls and feedback fit the viewport')
}

async function verifyMindmap(context) {
  await page.locator('#mnemox-chat-input').fill('/mindmap 画本章思维导图')
  const response = await postAndWait(page, '发送', chat)
  const body = response.request().postDataJSON()
  assert.equal(body.action, 'mindmap')
  assert.ok(!body.skill_id)
  assert.equal(response.status(), 200)
  const frames = (await response.text()).split(/\r?\n/).filter(line => line.startsWith('data: {'))
    .map(line => JSON.parse(line.slice(5)))
  const blocks = frames.filter(event => event.type === 'ui_block_created')
  assert.equal(blocks.length, 1)
  assert.equal(blocks[0].kind, 'mindmap')
  const map = page.locator('[data-mindmap-block]')
  await button(map, '全屏查看').click()
  await button(map, '退出全屏').click()
  await page.close()
  const messages = await openConversation(context)
  assert.equal(messages.length, 4)
  const [saved] = messages[3].ui_blocks
  assert.equal(saved.block_id, blocks[0].block_id)
  assert.equal(saved.chapter_id, 21)
  assert.match(saved.mermaid_source, /质数只有两个正因数/)
  await page.locator('[data-mindmap-block]').waitFor()
  assert(await (await singleCard()).five.isChecked())
  console.log('PASS /mindmap: expanded and reopened a chapter map alongside the saved answer without a model')
}

async function verifyAnkiFailure() {
  await page.goto(origin + '/anki')
  await button(page, '用 AI 出卡').click()
  const dialog = page.getByRole('dialog', { name: '用 AI 出卡' })
  const source = '质数只有两个正因数。'
  await dialog.locator('#gen-topic').fill('质数')
  await dialog.locator('#gen-source').fill(source)
  await dialog.locator('#gen-count').fill('1')
  let original
  for (const label of ['生成', '重试']) {
    const response = await postAndWait(dialog, label, generate)
    assert.equal(response.status(), 503, 'No provider configured')
    await dialog.getByRole('alert').filter({ hasText: /模型配置/ }).waitFor()
    await button(dialog, '重试').waitFor()
    assert.equal(await dialog.locator('#gen-topic').inputValue(), '质数')
    assert.equal(await dialog.locator('#gen-source').inputValue(), source)
    assert.equal(await dialog.locator('#gen-count').inputValue(), '1')
    const request = response.request()
    const key = await request.headerValue('idempotency-key')
    assert.ok(key)
    const current = { key, body: request.postDataJSON() }
    original ??= current
    assert.deepEqual(current, original)
  }
  await dialog.screenshot({ path: `${work}/anki-retry.png`, animations: 'disabled' })
  console.log('PASS Anki generation: real missing-model 503 retained inputs and retry key')
}

async function verifyConversationNotDrafted() {
  // No provider is configured in this fixture. Keep the real draft API, but
  // supply a synthetic SSE answer so the ordinary chat path remains observable.
  const drafts = []
  page.on('request', request => {
    if (request.url().endsWith('/agent/write/draft')) drafts.push(request.method())
  })
  const answer = '先看看这个反例改变了哪个前提。'
  await page.route(origin + chat, route => route.fulfill({
    status: 200, contentType: 'text/event-stream',
    body: `data: ${JSON.stringify({ content: answer })}\n\ndata: [DONE]\n\n`,
  }), { times: 1 })
  const message = '我想到一个反例，能帮我看看吗？'
  await page.locator('#mnemox-chat-input').fill(message)
  const response = await postAndWait(page, '发送', chat)
  assert.equal(response.request().postDataJSON().message, message)
  await page.getByText(answer, { exact: true }).first().waitFor()
  assert.deepEqual(drafts, [])
  console.log('PASS counterexample discussion stayed in chat with no draft request (synthetic SSE)')
}

try {
  const context = await browser.newContext({ locale: 'zh-CN', viewport: { width: 1440, height: 960 },
    serviceWorkers: 'block', reducedMotion: 'reduce' })
  context.setDefaultTimeout(30_000)
  await context.addInitScript(() => {
    localStorage.setItem('mx_locale', 'zh-CN')
    localStorage.setItem('sys_update_auto_check', 'false')
    localStorage.setItem('coach_turn_web_search', '0')
  })
  await context.route(url => url.origin !== origin, route => route.abort('blockedbyclient'))
  const externalRequests = []
  context.on('request', request => {
    if (new URL(request.url()).origin !== origin) externalRequests.push(request.url())
  })
  const posts = []
  context.on('request', request => {
    const path = new URL(request.url()).pathname
    if (request.method() === 'POST' && [chat, submit, generate].includes(path)) posts.push(path)
  })
  page = await context.newPage()
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(origin + '/login')
  await page.locator('#login-username').fill('crossmodelqa')
  await page.locator('#login-password').fill('V21_Synthetic_Test_Pass_27!')
  await page.locator('form button[type=submit]').click()
  const dismissed = await postAndWait(page, '稍后再说', '/api/coach/preferences/onboarding-complete')
  assert.ok(dismissed.ok())
  await page.close()
  assert.deepEqual(await openConversation(context), [])
  const event = await sendQuestion()
  const result = await answerWithLostReceipt(event)
  await verifyReopen(context, event, result)
  await verifyMindmap(context)
  await verifyConversationNotDrafted()
  await verifyAnkiFailure()
  assert.deepEqual(posts, [chat, submit, submit, chat, chat, generate, generate])
  assert.deepEqual(errors, [])
  assert.deepEqual(externalRequests, [], 'No requests left the local loopback browser')
} catch (error) {
  if (page && !page.isClosed()) {
    console.error(page.url(), (await page.locator('body').innerText()).slice(-2000))
    await page.screenshot({ path: `${work}/failure.png`, animations: 'disabled' })
  }
  throw error
} finally {
  await browser.close()
}
