// Started by scripts/capture_beta_showcase.py. No remote app or credential inputs.
import assert from 'node:assert/strict'
import { readFile, realpath, rename, writeFile } from 'node:fs/promises'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import path from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { build } from 'vite'

const root = fileURLToPath(new URL('../../', import.meta.url))
const work = await realpath(process.env.BETA_SHOWCASE_DIR ?? '.')
assert.equal(path.dirname(work), path.resolve(root))
assert.match(path.basename(work), /^\.beta-showcase-[\w-]+$/)
assert.equal(process.env.HOME, work)
assert(process.env.BETA_SHOWCASE_PASSWORD)
const outDir = path.join(work, 'dist')
await build({
  configLoader: 'runner',
  envDir: false,
  cacheDir: path.join(work, 'vite-cache'),
  base: '/',
  build: { outDir, emptyOutDir: true },
})

// The browser loads the actual Vite build. API requests, including cookies
// and multipart uploads, go to the actual FastAPI app via its ASGI interface.
const origin = 'http://127.0.0.1'
const contentTypes = {
  '.css': 'text/css', '.html': 'text/html', '.js': 'text/javascript',
  '.json': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.woff2': 'font/woff2',
}

const fixture = spawn(process.env.BETA_SHOWCASE_PYTHON, [process.env.BETA_SHOWCASE_FIXTURE, '--fixture-server'], {
  cwd: work,
  stdio: ['pipe', 'pipe', 'inherit'],
})
const calls = new Map()
let nextId = 0
createInterface({ input: fixture.stdout }).on('line', line => {
  const { id, status, headers, body } = JSON.parse(line)
  const pending = calls.get(id)
  calls.delete(id)
  const combined = {}
  for (const [name, value] of headers) {
    combined[name] = name in combined ? combined[name] + (name === 'set-cookie' ? '\n' : ', ') + value : value
  }
  pending.resolve({ status, headers: combined, body: Buffer.from(body, 'base64') })
})
function fixtureFailed(error) {
  for (const pending of calls.values()) pending.reject(error)
  calls.clear()
}
fixture.on('error', fixtureFailed)
fixture.on('exit', (status, signal) => fixtureFailed(Error('The isolated API exited: ' + (status ?? signal))))

async function forward(req, url) {
  const headers = await req.allHeaders()
  return new Promise((resolve, reject) => {
    const id = nextId++
    calls.set(id, { resolve, reject })
    fixture.stdin.write(JSON.stringify({
      id, method: req.method(), path: url.pathname + url.search, headers,
      body: req.postDataBuffer()?.toString('base64') ?? '',
    }) + '\n', error => {
      if (error) {
        calls.delete(id)
        reject(error)
      }
    })
  })
}

async function load(route) {
  const req = route.request()
  const url = new URL(req.url())
  if (url.origin !== origin) return route.abort()
  if (url.pathname.startsWith('/api/') || url.pathname === '/health') {
    return route.fulfill(await forward(req, url))
  }
  const file = path.resolve(outDir, '.' + decodeURIComponent(url.pathname))
  if (file !== outDir && !file.startsWith(outDir + path.sep)) return route.abort()
  const target = req.isNavigationRequest() ? path.join(outDir, 'index.html') : file
  const body = await readFile(target).catch(error => {
    if (error.code === 'ENOENT') return undefined
    throw error
  })
  if (!body) return route.fulfill({ status: 404 })
  return route.fulfill({ body, contentType: contentTypes[path.extname(target)] ?? 'application/octet-stream' })
}

let browser, page
const errors = []

try {
  browser = await chromium.launch({
    channel: 'chromium',
    headless: true,
    args: ['--disable-dev-shm-usage', '--disable-gpu', '--no-zygote', '--single-process'],
  })
  page = await browser.newPage({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    locale: 'zh-CN',
    timezoneId: 'UTC',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  })
  await page.route('**/*', load)
  await page.addInitScript(() => localStorage.setItem('theme_mode', 'warm'))
  page.on('pageerror', error => errors.push(error.message))
  page.setDefaultTimeout(15_000)

  const button = name => page.getByRole('button', { name, exact: true })
  const go = route => page.goto(origin + route)
  async function capture(name, ready) {
    await ready.waitFor()
    await page.evaluate(() => document.fonts.ready)
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    assert.deepEqual(errors, [])
    await page.screenshot({ path: path.join(work, name + '.png'), animations: 'disabled' })
    console.log('Captured ' + name)
  }

  await go('/login')
  await page.locator('#login-username').fill('test')
  await page.locator('#login-password').fill(process.env.BETA_SHOWCASE_PASSWORD)
  await page.locator('form button[type="submit"]').click()
  await page.waitForURL(url => url.pathname !== '/login')
  await button('稍后再说').click()
  await go('/today')
  await capture('today', button('结束今日学习'))

  await go('/roadmap?view=goal:1')
  await capture('roadmap', page.getByText('认识经纬网', { exact: true }).first())

  await go('/practice/101')
  const bank = '题目,参考答案,选项,知识点\n哪个量描述一个地点相对赤道的南北位置？,纬度,经度|纬度|海拔|比例尺,经纬度\n城市甲位于北纬 30°、东经 120°。哪个量用来比较它和赤道之间的南北位置？,纬度,经度|纬度|海拔|比例尺,经纬度'
  await page.getByLabel('选择题库 CSV').setInputFiles({
    name: 'geography.csv', mimeType: 'text/csv', buffer: Buffer.from(bank, 'utf8'),
  })
  await button('导入本目标题库').click()
  await page.getByRole('radio', { name: '经度', exact: true }).waitFor()
  // Reload so the transient CSV import confirmation is absent from the practice screenshot.
  await page.reload()
  await capture('practice', page.getByRole('heading', { name: '哪个量描述一个地点相对赤道的南北位置？' }))
  await page.getByRole('radio', { name: '经度', exact: true }).check()
  await page.getByRole('checkbox').check()
  await button('提交本次作答').click()
  await page.getByText('这次答案与题库依据不符', { exact: true }).waitFor()
  await button('安排一项补学').click()
  await button('完成这项补学').click()
  await page.getByText('补学已经完成，正在等待间隔复测日期。', { exact: true }).waitFor()
  // Only the disposable API's practice clock is advanced.
  await writeFile(path.join(work, 'elapsed.tmp'), '7')
  await rename(path.join(work, 'elapsed.tmp'), path.join(work, 'elapsed-days'))
  await go('/today')
  await button('查看目标复测').click()
  await page.getByRole('radio', { name: '纬度', exact: true }).check()
  await page.getByRole('checkbox').check()
  await button('提交复测回答').click()
  await page.getByText('独立复测通过，已按题库答案核对', { exact: true }).waitFor()
  await page.reload()
  await capture('evidence', page.getByText('你的复测原答 · 纬度', { exact: true }))

  await go('/conversations/1')
  await capture('coach', page.getByText('线延伸的方向', { exact: true }))
} catch (error) {
  if (page && !page.isClosed()) {
    console.error('Capture stopped at ' + new URL(page.url()).pathname)
    console.error((await page.locator('main').innerText({ timeout: 1500 }).catch(() => '')).slice(0, 2100))
  }
  throw error
} finally {
  await browser?.close()
  if (fixture.exitCode === null && fixture.signalCode === null) {
    fixture.stdin.end()
    await once(fixture, 'exit')
  }
}
