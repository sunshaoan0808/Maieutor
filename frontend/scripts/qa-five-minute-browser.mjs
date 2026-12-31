// Local baseline, not a proxy for human reading time or a live model benchmark.
// Run via: bash scripts/qa_v21_isolated_browser.sh five-minute
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright'

const origin = process.env.MNEMOX_QA_BASE_URL
const work = process.env.MNEMOX_QA_BROWSER_DIR
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin ?? '') || !/^\/tmp\/mnemox-v21-browser-[\w-]+$/.test(work ?? '')) {
  throw Error('Requires the disposable browser fixture')
}

const browser = await chromium.launch({ channel: 'chromium', headless: true, args: ['--disable-dev-shm-usage'] })
const button = (page, name) => page.getByRole('button', { name, exact: true })
const results = []

async function measure(scenario) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, timezoneId: 'Asia/Shanghai' })
  context.setDefaultTimeout(15_000)
  const times = {}
  const errors = []
  let requests = 0
  context.on('request', r => { if (new URL(r.url()).pathname.startsWith('/api/')) requests++ })
  context.on('response', r => {
    if (r.status() >= 400) errors.push(`${r.status()} ${new URL(r.url()).pathname}`)
  })
  try {
    const username = 'short' + randomBytes(5).toString('hex')
    const password = 'Fixture_' + randomBytes(12).toString('hex') + '7!'
    const created = await context.request.post(origin + '/api/auth/register', {
      data: { username, password, email: `${username}@example.com` },
    })
    assert.ok(created.ok(), `Fixture registration: ${created.status()}`)
    const page = await context.newPage()
    await page.goto(origin + '/login')
    await page.locator('#login-username').fill(username)
    await page.locator('#login-password').fill(password)
    requests = 0
    const start = performance.now()
    const mark = name => { times[name] = Math.round(performance.now() - start) }
    await page.locator('form button[type=submit]').click()
    const guide = page.getByRole('dialog').filter({ hasText: '先跑通一个学习闭环' })
    await guide.waitFor()
    mark('guide')
    if (scenario === 'book') {
      await button(guide, '稍后再说').click()
      await page.getByText('资料', { exact: true }).first().click()
      await page.locator('input[type=file][accept]').first().setInputFiles({
        name: '检索导论.md', mimeType: 'text/markdown', buffer: Buffer.from(
          '# 第一章 检索\n召回确定候选集合，重排改变候选集合内的顺序。候选中没有的文档，无法通过重新排序恢复。\n\n' +
          '## 课后习题\n1. 候选中没有手册，重排能找回吗？\n参考答案：不能，因为集合不变。\n2. 请解释召回与重排的区别。',
        ),
      })
      const start = page.locator('details').filter({ has: page.locator('summary', { hasText: '本次学习起点' }) })
      await start.locator('summary').click()
      await button(start, '试做课后习题').click()
      const probe = page.getByRole('region', { name: '教练开场微探针' })
      await probe.getByText('候选中没有手册，重排能找回吗？', { exact: true }).waitFor()
      assert.doesNotMatch(await probe.innerText(), /因为集合不变/)
      mark('textbookExercise')
      return { scenario, times, requests, errors }
    }
    const demo = scenario === 'demo'
    if (scenario === 'correct') {
      await page.route('**/api/coach/preferences/onboarding-complete', route => route.fulfill({ status: 503, json: { detail: 'QA' } }))
    }
    await button(guide, demo ? '用示例数据体验' : '试做一道样题').click()
    await guide.waitFor({ state: 'hidden' })
    if (demo) {
      const card = page.locator('section[aria-label="今日唯一主行动"]')
      await card.getByText(/用费曼法复述/).first().waitFor()
      await card.getByRole('button').first().click()
    }
    const exercise = page.locator('section[aria-label="任务练习"]')
    const answer = scenario === 'wrong' ? '能' : '不能'
    const input = demo ? exercise.locator('textarea').first() : exercise.getByRole('radio', { name: answer, exact: true })
    await input.waitFor()
    mark('question')
    const task = new URL(page.url()).pathname
    if (demo) await input.fill('用自己的话复述能发现解释不清的环节，再回到原文查证。')
    else await input.check()
    assert.equal(await exercise.getByRole('checkbox').count(), 0)
    const posted = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/attempts'))
    mark('submit')
    await button(exercise, '提交本次作答').click()
    const response = await posted
    assert.ok(response.ok(), `Attempt: ${response.status()}`)
    const receipt = await response.json()
    await exercise.getByText(/你的首次作答/).waitFor()
    mark('receipt')
    if (scenario === 'wrong' || scenario === 'correct') {
      assert.equal(receipt.score, scenario === 'wrong' ? 0 : 100)
      await exercise.getByText(/召回先确定候选文档/).waitFor()
      mark('explanation')
    } else {
      assert.equal(receipt.score, null, 'Free responses must not become formal passes')
      await exercise.getByText(/重新|重建|主动复述|重组/).first().waitFor()
      mark('reasoningFeedback')
    }

    // Close the tab without invoking any end-of-day action or generating a handoff via the API.
    await page.close()
    const next = await context.newPage()
    await next.goto(origin + '/today')
    const card = next.locator('section[aria-label="今日唯一主行动"]')
    await card.waitFor()
    mark('today')
    const recommendation = await card.innerText()
    await card.getByRole('button').first().click()
    await next.waitForURL(url => url.pathname !== '/today')
    const destination = new URL(next.url()).pathname
    const sameTask = destination === task
    if (scenario === 'correct') {
      assert.ok(sameTask, 'Continue at the related exercise rather than returning to the library')
      await next.getByRole('heading', { name: /正确条款已在候选里/ }).waitFor()
      await next.getByRole('radio', { name: '候选排序和截断', exact: true }).check()
      await button(next, '提交本次作答').click()
      await next.getByText('本题独立答对', { exact: true }).waitFor()
      mark('changedConditionAnswered')
    } else if (demo) {
      await next.getByRole('heading', { name: /一位同学看完教程/ }).waitFor()
      mark('applicationAfterExplanation')
    } else if (sameTask) {
      await next.getByText(/你的首次作答/).waitFor()
      mark('recoveredAttempt')
    }
    if (scenario === 'wrong') {
      assert.ok(sameTask, 'Remediation should return to the original task')
      await next.getByText(`你的首次作答 · ${answer}`, { exact: true }).waitFor()
      await next.getByText(/召回先确定候选文档/).waitFor()
      await button(next, '完成这项补学').waitFor()
      mark('recoveredFeedback')
      await button(next, '完成这项补学').click()
      await next.getByText(/补学已经完成，正在等待间隔复测日期/).waitFor()
      await next.reload()
      await next.getByText(/补学已经完成，正在等待间隔复测日期/).waitFor()
      assert.equal(await button(next, '提交复测回答').count(), 0)
      mark('confirmedDeferredRetest')
    }
    return { scenario, times, requests, errors, score: receipt.score, assistance: receipt.hint_exposure,
      scheduled: Boolean(receipt.remediation?.retest), recommendation, destination, sameTask }
  } finally {
    await context.close()
  }
}

try {
  for (const scenario of ['wrong', 'correct', 'demo', 'book']) {
    const result = await measure(scenario)
    results.push(result)
    console.log(JSON.stringify(result))
  }
  const output = `${work}/five-minute.json`
  await writeFile(output, JSON.stringify({ unit: 'ms since login click', model: 'none', results }, null, 2))
  console.log(`Browser observations only; check feedback and resumption separately: ${output}`)
} finally {
  await browser.close()
}
