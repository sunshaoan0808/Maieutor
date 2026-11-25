// Chromium acceptance for v2.1 with a real local API and a disposable fixture.
import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const origin = process.env.MNEMOX_QA_BASE_URL
const artifacts = process.env.MNEMOX_QA_BROWSER_DIR
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin ?? '') || !artifacts?.startsWith('/tmp/mnemox-v21-browser-')) {
  throw new Error('Start this test with scripts/qa_v21_isolated_browser.sh')
}

async function login(page, username) {
  await page.goto(origin + '/login')
  await page.locator('#login-username').fill(username)
  await page.locator('#login-password').fill('V21_Synthetic_Test_Pass_27!')
  await page.locator('form button[type="submit"]').click()
  await page.waitForURL(url => url.pathname !== '/login', { timeout: 20000 })
}

const launchBrowser = () => chromium.launch({
  headless: true,
  channel: 'chromium',
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--single-process', '--no-zygote', '--renderer-process-limit=1', '--num-raster-threads=1'],
})
let browser = await launchBrowser()
let page
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  await context.addInitScript(() => localStorage.setItem('mx_locale', 'zh-CN'))
  page = await context.newPage()
  page.setDefaultTimeout(12000)
  const duplicateKeys = []
  page.on('console', msg => {
    if (msg.type() === 'error' && /two children with the same key/.test(msg.text())) duplicateKeys.push(msg.text())
  })
  page.on('pageerror', error => console.log('[pageerror]', error.message))
  let sent = 0
  let failNextSend = false
  await page.route('**/api/chat/send', async route => {
    sent++
    if (failNextSend) {
      failNextSend = false
      await route.fulfill({ status: 503, json: { detail: 'Synthetic temporary failure' } })
      return
    }
    await route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: 'data: {"type":"text_delta","content":"Synthetic response"}\n\ndata: [DONE]\n\n',
    })
  })
  await login(page, 'v21qaowner')
  await page.getByRole('button', { name: '稍后再说', exact: true }).click()
  await page.goto(origin + '/conversations/1')
  const chatInput = page.locator('#mnemox-chat-input')
  await chatInput.fill('/ro')
  const picker = page.getByRole('group', { name: '选择聊天 Skill' })
  await picker.waitFor()
  await chatInput.evaluate(el => el.dispatchEvent(new KeyboardEvent('keydown', {
    key: 'Enter', bubbles: true, cancelable: true, isComposing: true, keyCode: 229,
  })))
  assert(await picker.isVisible())
  assert.equal(sent, 0)
  await chatInput.press('Escape')
  await picker.waitFor({ state: 'hidden' })
  assert.equal(await chatInput.inputValue(), '/ro')
  await chatInput.fill('/')
  await chatInput.press('ArrowDown')
  await chatInput.press('Enter')
  assert.equal(sent, 0)
  await page.getByRole('button', { name: '退出 Skill ×' }).click()
  await chatInput.fill('先保留这句')
  await chatInput.press('Shift+Enter')
  assert.equal(await chatInput.inputValue(), '先保留这句\n')
  console.log('PASS desktop keyboard, composition event, Escape, and Shift+Enter')

  const addQuestions = page.getByRole('button', { name: '从资料出题', exact: true })
  await addQuestions.first().waitFor()
  assert.deepEqual(duplicateKeys, [], 'The first user and first conversation share numeric ID 1')
  assert.equal(await addQuestions.count(), 1)
  await addQuestions.click()
  const card = page.getByRole('region', { name: '独立练习' })
  await card.waitFor()
  assert.equal(await card.getByRole('textbox').count(), 4)
  assert.equal(await page.getByText('PRIVATE SYNTHETIC ANSWER').count(), 0)
  for (let number = 1; number <= 4; number++) {
    await card.getByRole('textbox', { name: `第 ${number} 题答案` }).fill(`独立作答 ${number}`)
  }
  const append = card.getByRole('button', { name: '填入聊天草稿' })
  await append.click()
  await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === '问教练')
  const combined = await chatInput.inputValue()
  assert(combined.startsWith('先保留这句'))
  assert(combined.includes('独立作答 4'))
  await append.click()
  assert.equal(await chatInput.inputValue(), combined)
  assert.equal(sent, 0)

  await page.reload()
  await card.waitFor()
  assert.equal(await card.getByRole('textbox', { name: '第 4 题答案' }).inputValue(), '独立作答 4')
  await page.screenshot({ path: artifacts + '/desktop-question-set.png', animations: 'disabled' })
  console.log('PASS real question-set persistence, answer restore, append, deduplication and no send')

  await page.setViewportSize({ width: 390, height: 844 })
  const answerBox = await card.getByRole('textbox', { name: '第 4 题答案' }).boundingBox()
  assert(answerBox && answerBox.x >= 0 && answerBox.x + answerBox.width <= 390)
  await page.screenshot({ path: artifacts + '/mobile-question-set.png', animations: 'disabled' })
  await page.goto(origin + '/roadmap?view=goal:1')
  await page.getByRole('button', { name: /^和教练聊天/ }).click()
  const quick = page.getByRole('dialog', { name: '和教练聊天' })
  await quick.getByRole('button', { name: '查看下一步' }).click()
  await quick.getByText(/之前未完成的任务继续/).waitFor()
  const input = quick.getByRole('textbox', { name: '问教练' })
  await input.fill('/ro')
  await input.press('Enter')
  await quick.getByRole('button', { name: '退出 Skill ×' }).waitFor()
  assert.equal(sent, 0)
  const send = await quick.getByRole('button', { name: '发送', exact: true }).boundingBox()
  assert(send && send.x >= 0 && send.x + send.width <= 390 && send.y + send.height <= 844)
  await page.screenshot({ path: artifacts + '/mobile-quick-chat.png', animations: 'disabled' })
  await quick.getByRole('button', { name: '继续学习' }).click()
  await quick.waitFor({ state: 'hidden' })
  assert(followsGoal(page.url()))
  console.log('PASS 390px QuickChat with shared keyboard behavior, visible send and scoped action')

  const notes = '/api/obsidian/sync-vault/schedules'
  const enroll = await page.evaluate(async notes => {
    const response = await fetch(notes, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ vault_ref: 'study', consent: true }),
    })
    return { status: response.status, data: await response.json() }
  }, notes)
  assert.equal(enroll.status, 200, JSON.stringify(enroll))
  await page.waitForFunction(async notes => {
    const response = await fetch(notes)
    const schedules = await response.json()
    return Array.isArray(schedules) && schedules[0]?.last_summary?.created === 1
  }, notes, { timeout: 25000 })
  console.log('PASS actual Vault background worker with first-party authenticated authorization')

  await page.goto(origin + '/conversations/1')
  await chatInput.fill('失败后仍保留这一段')
  failNextSend = true
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await page.getByText('回复未完成', { exact: true }).first().waitFor()
  assert.equal(await chatInput.inputValue(), '失败后仍保留这一段')
  assert.equal(sent, 1)
  console.log('PASS composer preserves unsent text when the real request receives a 503')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('#mnemox-chat-input')?.value === '')
  assert.equal(sent, 2)
  console.log('PASS a successful retry clears the same draft after completion')

  await context.close()
  await browser.close()
  browser = await launchBrowser()
  const otherContext = await browser.newContext({ viewport: { width: 390, height: 844 } })
  const other = await otherContext.newPage()
  page = other
  await login(other, 'v21qaother')
  const foreign = await other.evaluate(async notes => {
    const hiddenChat = await fetch('/api/conversations/1')
    const hiddenSchedules = await fetch(notes)
    return { chat: hiddenChat.status, schedules: await hiddenSchedules.json() }
  }, notes)
  assert.equal(foreign.chat, 404)
  assert.deepEqual(foreign.schedules, [])
  await otherContext.close()
  console.log('PASS second authenticated browser account cannot access the first account data')
} catch (error) {
  if (page && !page.isClosed()) {
    console.error('Browser route on failure:', page.url())
    console.error((await page.locator('body').innerText()).slice(-2500))
    await page.screenshot({ path: artifacts + '/failure.png', animations: 'disabled' })
  }
  throw error
} finally {
  await browser.close()
}

function followsGoal(url) {
  const target = new URL(url)
  return target.pathname === '/roadmap' && target.searchParams.get('view') === 'goal:1'
}
