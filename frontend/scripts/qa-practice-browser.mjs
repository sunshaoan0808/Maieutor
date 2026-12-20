// Exercise real UI and API routes against scripts/qa_v21_isolated_browser.sh practice.
import assert from 'node:assert/strict'
import { rename, writeFile } from 'node:fs/promises'
import { execFileSync } from 'node:child_process'
import { chromium } from 'playwright'

const origin = process.env.MNEMOX_QA_BASE_URL
const work = process.env.MNEMOX_QA_BROWSER_DIR
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin || '') || !/^\/tmp\/mnemox-v21-browser-[\w-]+$/.test(work || '')) {
  throw Error('Start with the isolated practice fixture')
}

let browser, page
const pageErrors = []
async function login(user, width = 1440) {
  browser = await chromium.launch({ channel: 'chromium', headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--single-process', '--no-zygote', '--num-raster-threads=1'] })
  page = await browser.newPage({ viewport: { width, height: width === 1440 ? 900 : 844 }, reducedMotion: 'reduce' })
  page.on('pageerror', e => pageErrors.push(e.message))
  page.setDefaultTimeout(14000)
  await page.goto(origin + '/login')
  await page.locator('#login-username').fill(user)
  await page.locator('#login-password').fill('V21_Synthetic_Test_Pass_27!')
  await page.locator('form button[type="submit"]').click()
  await page.waitForURL(url => url.pathname !== '/login')
}
const button = label => page.getByRole('button', { name: label, exact: true })
async function assertLayout(name) {
  const view = await page.evaluate(() => ({
    width: document.documentElement.clientWidth,
    scroll: document.documentElement.scrollWidth,
    outside: [...document.querySelectorAll('section[aria-label="任务练习"] button, section[aria-label="任务练习"] textarea, section[aria-label="任务练习"] fieldset label')]
      .filter(e => e.getClientRects().length).filter(e => { const r = e.getBoundingClientRect(); return r.left < -1 || r.right > innerWidth + 1 }).map(e => e.textContent),
  }))
  assert(view.scroll <= view.width + 1, JSON.stringify(view))
  assert.deepEqual(view.outside, [])
  await page.screenshot({ path: work + '/' + name + '.png', animations: 'disabled' })
}
async function day(value) {
  await writeFile(work + '/elapsed.tmp', String(value))
  await rename(work + '/elapsed.tmp', work + '/elapsed-days')
  await page.reload()
}
async function waitText(text) { await page.getByText(text, { exact: true }).first().waitFor() }

try {
  await login('v21qaother')
  await button('试做一道样题').waitFor()
  await assertLayout('welcome-desktop')
  await button('试做一道样题').click()
  await page.waitForURL(/\/practice\/\d+$/)
  const address = page.url()
  await page.getByRole('radio', { name: '能', exact: true }).focus()
  await page.keyboard.press('Space')
  assert.equal(await page.getByRole('checkbox').count(), 0)
  await assertLayout('practice-desktop')
  let pending = true
  const received = []
  await page.route('**/api/learning/outcomes/tasks/*/attempts', async route => {
    const res = await route.fetch()
    assert(res.ok(), String(res.status()))
    received.push((await res.json()).evaluation_id)
    if (pending) {
      pending = false
      await route.fulfill({ status: 503, json: { detail: '合成测试：提交回执暂时丢失' } })
    } else await route.fulfill({ response: res })
  })
  await button('提交本次作答').click()
  await page.getByRole('alert').filter({ hasText: '提交回执暂时丢失' }).waitFor()
  await button('提交本次作答').click()
  await waitText('这次答案与题库依据不符')
  assert.equal(received.length, 2)
  assert.equal(received[0], received[1])
  await page.reload()
  await waitText('你的首次作答 · 能')
  console.log('PASS welcome, keyboard first attempt, lost receipt replay and persisted answer')
  await button('完成这项补学').waitFor()
  await day(3)
  await button('完成这项补学').waitFor()
  assert.equal(await page.getByRole('radio').count(), 0)
  assert.equal(await page.getByText(/正确条款已在候选里/).count(), 0)
  await button('完成这项补学').click()
  await waitText('补学已经完成，正在等待间隔复测日期。')
  await day(4)
  await waitText('补学已经完成，正在等待间隔复测日期。')
  assert.equal(await button('提交复测回答').count(), 0)
  console.log('PASS overdue follow-up remains actionable, completed follow-up waits, held-out prompt stays hidden')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.evaluate(() => localStorage.setItem('theme_mode', 'dark'))
  await day(7)
  await page.goto(origin + '/today')
  await button('开始复测').first().click()
  await page.waitForURL(url => url.pathname.startsWith('/practice/') && url.searchParams.has('evaluation'))
  await page.getByRole('radio', { name: '候选排序和截断' }).waitFor()
  assert.equal(await page.evaluate(() => document.documentElement.dataset.mxTheme), 'dark')
  await assertLayout('practice-phone-dark')
  await page.getByRole('radio', { name: '候选排序和截断' }).check()
  // A source owner edits their bank while this page is open. Only the disposable fixture changes.
  execFileSync('python3', ['-c', [
    'import sqlite3, sys',
    'with sqlite3.connect(sys.argv[1]) as db:',
    '    result = db.execute("UPDATE questions SET content = content || ? WHERE content LIKE ?", ("（更新题面）", "正确条款已在候选里%"))',
    '    assert result.rowcount == 1',
  ].join('\n'), work + '/browser.db'])
  await button('提交复测回答').click()
  // The direct retest closes on a changed source. Re-enter via the newly resolved action.
  await waitText('这项复测目前无法作答，请回到今天查看最新安排。')
  await page.getByRole('link', { name: '回到今天' }).click()
  await button('开始复测').first().click()
  await waitText('题库有可用的新题，请按当前题面作答。')
  assert.equal(await page.getByRole('radio', { name: '候选排序和截断' }).isChecked(), false)
  assert.equal(await page.getByRole('checkbox').count(), 0)
  assert(await button('提交复测回答').isDisabled())
  await page.getByRole('radio', { name: '候选排序和截断' }).check()
  await button('提交复测回答').click()
  await waitText('你的复测原答 · 候选排序和截断')
  await page.goto(address)
  await waitText('你的复测原答 · 候选排序和截断')
  assert(await page.getByText('独立复测通过，已按题库答案核对').isVisible())
  console.log('PASS day-seven variant, changed source clears stale answers, real rule scoring and durable receipt on phone in dark mode')
  await browser.close()
  await login('v21qaowner', 390)
  await button('稍后再说').click()
  await page.goto(address)
  await page.getByRole('alert').filter({ hasText: /不存在|无权/ }).waitFor()
  await page.goto(origin + '/goals')
  await button('任务操作').first().click()
  await page.getByText('练习与复测', { exact: true }).click()
  await page.getByRole('textbox', { name: '你的答案' }).fill('这是我对自己资料里的开放题的回答。')
  await button('提交本次作答').click()
  await waitText('原答已保存，待独立核验')
  await assertLayout('practice-own-phone')
  assert.deepEqual(pageErrors, [])
  console.log('PASS own-material task entry, subjective answer stays unscored, account isolation and no page crashes')
  await browser.close()
  await login('v21qafresh')
  await button('稍后再说').click()
  await day(0)
  await page.goto(origin + '/goals')
  await button('新建目标').first().click()
  await page.locator('#goal-title').fill('我的地理复习')
  await button('创建目标').click()
  await button('添加任务').click()
  await page.locator('#task-title').fill('独立辨认经纬度')
  await button('添加').click()
  await button('任务操作').first().click()
  await page.getByText('练习与复测', { exact: true }).click()
  await page.getByText('导入自己的题库', { exact: true }).click()
  const bank = '题目,参考答案,选项,知识点\n表示南北位置的是？,纬度,经度|纬度,经纬度\n由本初子午线量起的是？,经度,经度|纬度,经纬度'
  await page.getByLabel('选择题库 CSV').setInputFiles({
    name: 'geography.csv', mimeType: 'text/csv', buffer: Buffer.from(bank, 'utf8'),
  })
  await button('导入本目标题库').click()
  await waitText('已加入 2 题，跳过 0 道重复题。')
  await button('导入本目标题库').click()
  await waitText('已加入 0 题，跳过 2 道重复题。')
  await page.getByRole('radio', { name: '经度', exact: true }).check()
  await button('提交本次作答').click()
  await button('完成这项补学').click()
  await waitText('补学已经完成，正在等待间隔复测日期。')
  await day(7)
  await page.goto(origin + '/today')
  await button('开始复测').first().click()
  await waitText('由本初子午线量起的是？')
  const practiceAddress = new URL(page.url())
  practiceAddress.searchParams.delete('retest_id')
  await page.getByRole('radio', { name: '经度', exact: true }).check()
  await button('提交复测回答').click()
  await waitText('你的复测原答 · 经度')
  await page.goto(practiceAddress.href)
  await waitText('独立复测通过，已按题库答案核对')
  assert.deepEqual(pageErrors, [])
  console.log('PASS blank account creates goal and task, imports its own CSV twice, resumes its exact due retest from Today, and earns verified evidence')
} catch (error) {
  if (page && !page.isClosed()) {
    await page.screenshot({ path: work + '/practice-failure.png' }).catch(() => {})
    console.error((await page.locator('body').innerText()).slice(-2000))
  }
  throw error
} finally { await browser?.close() }
