// Run on the disposable loopback workspace seeded by qa_v21_isolated_browser.sh.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright'

const origin = process.env.MNEMOX_QA_BASE_URL
const work = process.env.MNEMOX_QA_BROWSER_DIR
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin || '') || !/^\/tmp\/mnemox-v21-browser-[\w-]+$/.test(work || '')) throw Error('Requires the isolated fixture')
const browser = await chromium.launch({ headless: true, channel: 'chromium',
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--no-zygote', '--single-process', '--disable-gpu', '--num-raster-threads=1'] })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce', timezoneId: 'Asia/Shanghai' })
const errors = []
const runs = []
page.on('pageerror', error => errors.push(error.message))
page.setDefaultTimeout(12000)
const button = (name, root=page) => root.getByRole('button', { name, exact: true })
async function layout(name, capture=false) {
  const stats = await page.evaluate(() => ({ width: innerWidth, documentWidth: document.documentElement.scrollWidth,
    dialog: [...document.querySelectorAll('[role="dialog"]')].filter(el => el.getClientRects().length).map(el => {
      const r=el.getBoundingClientRect()
      return { width: Math.round(r.width), x: Math.round(r.left), right: Math.round(r.right), height: Math.round(r.height) }
    }), theme: document.documentElement.dataset.mxTheme }))
  assert(stats.documentWidth <= stats.width+1, name+' '+JSON.stringify(stats))
  assert(stats.dialog.every(box=>box.x>=-1 && box.right<=stats.width+1), name+' '+JSON.stringify(stats.dialog))
  runs.push([name, stats.width, stats.theme])
  if (capture) await page.screenshot({path: work + '/' + name + '.png', animations: 'disabled'})
}

try {
  await page.goto(origin+'/login')
  await page.locator('#login-username').fill('v21qaowner')
  await page.locator('#login-password').fill('V21_Synthetic_Test_Pass_27!')
  await page.locator('form button[type=submit]').click()
  await button('稍后再说').click()
  await page.goto(origin+'/today')
  await button('结束今日学习').click()
  let dialog = page.getByRole('dialog')
  await dialog.getByLabel('路线阶段', {exact: true}).fill('S3 · Agent 与 Runtime')
  await dialog.getByLabel('教学轮次（可选）').fill('2')
  await dialog.getByLabel('下一课', {exact: true}).fill('S2-01 Tool Calling')
  await dialog.getByLabel('下次从这里继续').fill('先读 json.loads 和工具参数校验。')
  await dialog.getByLabel('本次已完成').fill('复盘第一轮的概念')
  await dialog.getByLabel('尚未验收').fill('独立修改工具分发')
  await layout('handoff-edit-desktop', true)
  await button('保存交接卡',dialog).click()
  await dialog.getByText('交接卡已保存',{exact:true}).waitFor()
  assert(await dialog.getByText('第 1 版',{exact:false}).isVisible())
  await page.keyboard.press('Escape')
  await page.reload()
  await button('查看上次交接').click()
  await dialog.getByRole('heading',{name:'S2-01 Tool Calling'}).waitFor()
  await page.keyboard.press('Escape')
  await page.setViewportSize({width:390,height:844})
  await page.evaluate(()=>localStorage.setItem('theme_mode','dark'))
  await page.reload()
  await button('结束今日学习').click()
  await dialog.getByLabel('下次从这里继续').fill('先定位分发器，再自己改一个边界条件。')
  await button('保存交接卡',dialog).click()
  await dialog.getByText('交接卡已保存',{exact:true}).waitFor()
  await dialog.getByText('第 2 版',{exact:false}).waitFor()
  await layout('handoff-saved-phone',true)
  await page.keyboard.press('Escape')
  for (const [width,height,theme] of [[360,800,'dark'],[390,844,'warm'],[768,1024,'dark'],[1440,900,'warm']]) {
    await page.setViewportSize({width,height})
    await page.evaluate(t=>localStorage.setItem('theme_mode',t),theme)
    for (const route of ['/today','/goals','/roadmap','/materials','/review','/conversations/1','/practice/1']) {
      await page.goto(origin+route)
      await page.locator('main').waitFor()
      await page.waitForFunction(() => (document.querySelector('main')?.innerText || '').trim().length > 20)
      await page.waitForLoadState('networkidle', {timeout: 2500}).catch(() => {})
      await page.evaluate(()=>document.fonts.ready)
      if (route==='/practice/1') await page.getByText('你的答案',{exact:true}).waitFor()
      if (route==='/today') await button('结束今日学习').waitFor()
      await layout('route-'+route.split('/')[1]+'-'+width, [390,1440].includes(width) && ['/today','/roadmap','/materials'].includes(route))
    }
  }
  // One compact proof at each size as seen by a returning learner.
  await page.goto(origin+'/today')
  await button('查看上次交接').click()
  await dialog.locator('p').filter({hasText:'先定位分发器，再自己改一个边界条件。'}).waitFor()
  assert.deepEqual(errors,[])
  await writeFile(work+'/handoff-views.json',JSON.stringify(runs))
  console.log('PASS real editable draft, v1 and v2 on same day, refresh and keyboard close')
  console.log('PASS '+runs.length+' layout observations across study routes, current themes and viewport sizes; no page errors')
} catch (err) {
  console.error('At '+page.url()+' '+(await page.locator('body').innerText()).slice(-1200))
  await page.screenshot({path:work+'/handoff-ui-failure.png'}).catch(()=>{})
  throw err
} finally { await browser.close() }
