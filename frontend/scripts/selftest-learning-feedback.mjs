// Real application + real HTTP + throwaway SQL; only the model is scripted.
import assert from 'node:assert/strict'
import {spawn, execFile} from 'node:child_process'
import {createWriteStream,existsSync} from 'node:fs'
import {mkdir,mkdtemp,writeFile,rm} from 'node:fs/promises'
import {resolve,join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {promisify} from 'node:util'
import {createServer} from 'node:net'
import {chromium} from 'playwright'
if (process.env.MNEMOX_FEEDBACK_ACCEPTANCE !== '1') throw Error('Explicit isolated acceptance opt-in required')
const root=resolve(fileURLToPath(new URL('../..',import.meta.url)))
const py=process.env.MNEMOX_FEEDBACK_TEST_PYTHON || join(root,'backend/venv/bin/python')
if (!existsSync(py)) throw Error('Test Python interpreter is unavailable')
await mkdir(join(root,'output'),{recursive:true})
const out=await mkdtemp(join(root,'output/feedback-real-'))
const uiPort=15189,apiPort=18194,base=`http://127.0.0.1:${uiPort}`
const env=Object.fromEntries(['PATH','HOME','LANG'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]))
Object.assign(env,{PYTHONPATH:join(root,'backend'),ENVIRONMENT:'test',DEBUG:'false',
 DATABASE_URL:`sqlite+aiosqlite:///${join(out,'acceptance.db')}`,MNEMOX_DATA_DIR:join(out,'data'),
 SECRET_KEY:'isolated-feedback-acceptance-secret-never-production',MNEMOX_FEEDBACK_ACCEPTANCE:'1',
 APP_UPDATE_MANIFEST_URL:'',RATE_LIMIT_ENABLED:'false',RAG_ENABLED:'false',MCP_ENABLED:'false',COACH_IDLE_DIGEST_ENABLED:'false',
 OUTBOX_WORKER_ENABLED:'false',AGENT_RUNTIME_SCHEDULER_ENABLED:'false',KNOWLEDGE_V2_ENABLED:'false',
 KNOWLEDGE_LLM_EXTRACTION_ENABLED:'false',GRAPH_BACKEND:'sql',NEO4J_GRAPH_ENABLED:'false',
 CORS_ORIGINS:JSON.stringify([base]),MNEMOX_API_PROXY_TARGET:`http://127.0.0.1:${apiPort}`,
 OMP_NUM_THREADS:'1',OPENBLAS_NUM_THREADS:'1',GOMAXPROCS:'1',RAYON_NUM_THREADS:'1',UV_THREADPOOL_SIZE:'1'})
const children=[],passed=[],errors=[]
let browser,context,page,failure
const delay=ms=>new Promise(r=>setTimeout(r,ms))
async function free(port) {
 const s=createServer();await new Promise((res,rej)=>s.once('error',rej).listen(port,'127.0.0.1',res))
 await new Promise(res=>s.close(res))
}
function start(name,exe,args,cwd) {
 const log=createWriteStream(join(out,name+'.log'))
 const child=spawn(exe,args,{cwd,env,stdio:['ignore','pipe','pipe'],detached:true})
 child.stdout.pipe(log);child.stderr.pipe(log);children.push({child,log});return child
}
async function ready(url,child) {
 for(let i=0;i<120;i++) {
  if(child.exitCode!==null) throw Error('Server exited; inspect '+out)
  try {if((await fetch(url,{signal:AbortSignal.timeout(1000)})).ok)return}catch{}
  await delay(250)
 }
 throw Error('Server readiness timed out')
}
async function api(path,method='GET',body) {
 return page.evaluate(async ({path,method,body})=>{
  const {apiFetch}=await import('/src/services/apiClient.ts')
  return apiFetch(path,{method,...(body===undefined?{}:{body:JSON.stringify(body)})})
 },{path,method,body})
}
function record(name){passed.push(name);console.log('PASS',name)}
try {
 await free(apiPort);await free(uiPort)
 const server=start('backend',py,[join(root,'backend/scripts/feedback_acceptance_server.py'),'--port',String(apiPort)],out)
 await ready(`http://127.0.0.1:${apiPort}/health`,server)
 const ui=start('frontend',process.execPath,[join(root,'frontend/node_modules/vite/bin/vite.js'),'--host','127.0.0.1','--port',String(uiPort),'--strictPort'],join(root,'frontend'))
 await ready(base,ui)
 browser=await chromium.launch({headless:true,...(process.env.MNEMOX_FEEDBACK_CHROME_PATH?{executablePath:process.env.MNEMOX_FEEDBACK_CHROME_PATH}:{}),
  args:['--no-sandbox','--disable-gpu','--renderer-process-limit=2','--num-raster-threads=1']})
 context=await browser.newContext({viewport:{width:1280,height:900}})
 await context.route('**/*',route=>{
  const u=new URL(route.request().url())
  return u.origin===base||u.protocol==='data:'||u.protocol==='blob:'?route.continue():route.abort()
 })
 page=await context.newPage();page.setDefaultTimeout(20000)
 page.on('pageerror',e=>errors.push(e.message))
 page.on('response',response=>{
  const url=new URL(response.url())
  if(url.origin===base&&url.pathname.startsWith('/api/')&&response.status()>=500)
   errors.push(`${response.status()} ${url.pathname}`)
 })
 await page.goto(base+'/login')
 const username=await page.evaluate(async()=>{
  const {register}=await import('/src/services/authApi.ts')
  const {useAuthStore}=await import('/src/stores/authStore.ts')
  const username='feedback_e2e_'+crypto.randomUUID().slice(0,8)
  const password='Synthetic-only-'+crypto.randomUUID()
  await register(username,username+'@example.com',password)
  await useAuthStore.getState().login(username,password)
  return username
 })
 await page.getByLabel('这次想学会什么？',{exact:true}).waitFor()
 assert.equal(await page.getByLabel('粘贴 API Key',{exact:true}).count(),0)
 await page.getByRole('button',{name:'稍后再说',exact:true}).click()
 record('real-registration-and-goal-first-onboarding')
 const seeded=await promisify(execFile)(py,[join(root,'backend/scripts/feedback_acceptance_server.py'),'--seed',username],{cwd:out,env})
 const fixture=JSON.parse(seeded.stdout.trim())
 await page.goto(`${base}/materials?id=${fixture.material_id}&chapter=${fixture.chapter_id}&task=${fixture.task_id}`)
 await page.getByRole('button',{name:'学完了，讲给我听',exact:true}).click()
 await page.locator('#eval-output').fill('An index always makes every query faster.')
 await page.getByRole('button',{name:'开始评估',exact:true}).click()
 await page.getByText('本次反馈已保存，下次进入可以继续查看。',{exact:true}).waitFor()
 assert.match(await page.getByRole('dialog').textContent(),/45/)
 let history=await api('/api/learning/evaluations?task_id='+fixture.task_id)
 assert.equal(history.evaluations.length,1)
 assert.equal(history.evaluations[0].next_step.focus_concepts[0].id,fixture.concept_id)
 record('learning-to-grounded-feedback-persisted')
 await page.reload()
 await page.getByRole('button',{name:'学完了，讲给我听',exact:true}).click()
 await page.getByText('本次反馈已保存，下次进入可以继续查看。',{exact:true}).waitFor()
 assert.match(await page.getByRole('dialog').textContent(),/45/)
 record('feedback-restored-after-full-page-reload')
 await page.getByRole('button',{name:'改一改再评',exact:true}).click()
 await page.locator('#eval-output').fill('An index may not help when a low-selectivity query reads most rows.')
 await page.getByRole('button',{name:'开始评估',exact:true}).click()
 await page.locator('[data-feedback-comparison]').waitFor()
 assert.match(await page.locator('[data-feedback-comparison]').textContent(),/这次有改善/)
 history=await api('/api/learning/evaluations?task_id='+fixture.task_id)
 assert.equal(history.evaluations.length,2)
 assert.equal(history.evaluations[0].comparison.comparable,true)
 assert(history.evaluations[0].next_step.review_at)
 assert.equal((await api('/api/study-sessions/current')).session, null, 'Passing revision must close the active study session')
 await page.screenshot({path:join(out,'evaluation-comparison-desktop.png')})
 record('revision-uses-new-version-and-shows-comparison-and-review')
 await page.setViewportSize({width:390,height:844})
 await page.getByRole('button',{name:'出 3 道题考我',exact:true}).click()
 const fillQuiz=async prefix=>{
  for(let i=0;i<3;i++){
   await page.getByText(`${i+1} / 3`,{exact:true}).waitFor()
   await page.getByRole('dialog').getByRole('textbox').fill(prefix+' '+i)
   await page.getByRole('button',{name:i===2?'提交答案':'保存并继续',exact:true}).click()
  }
  await page.getByText('章节小测结果',{exact:true}).waitFor()
 }
 await fillQuiz('First recall')
 await page.getByRole('button',{name:'再做一次',exact:true}).click()
 await page.getByText(/本次针对上次的薄弱点/).waitFor()
 await fillQuiz('Independent application')
 await page.locator('[data-feedback-comparison]').waitFor()
 const latest=await api('/api/quiz/chapters/'+fixture.chapter_id+'/latest')
 assert.equal(latest.attempt.result.comparison.comparable,true)
 assert.equal(latest.attempt.result.comparison.changes[0].change,'improved')
 assert.equal(await page.getByRole('dialog').evaluate(el=>el.scrollWidth<=el.clientWidth+2),true)
 await page.screenshot({path:join(out,'quiz-comparison-mobile.png')})
 record('targeted-new-quiz-comparison-saved-on-mobile')
 assert.deepEqual(errors,[])
} catch(e) {failure=String(e.stack||e);process.exitCode=1;console.error(failure)
 if(page){
  console.error('VISIBLE PAGE:',await page.locator('body').innerText().catch(()=>''))
  await page.screenshot({path:join(out,'failure.png')}).catch(()=>{})
 }
} finally {
 if(context)await context.close().catch(()=>{})
 if(browser)await browser.close().catch(()=>{})
 for(const {child,log} of children.reverse()){
  if(child.pid&&child.exitCode===null){
   try{process.kill(-child.pid,'SIGTERM')}catch{}
   for(let i=0;i<30&&child.exitCode===null;i++)await delay(100)
   if(child.exitCode===null)try{process.kill(-child.pid,'SIGKILL')}catch{}
  }log.end()
 }
 for(const name of ['acceptance.db','acceptance.db-wal','acceptance.db-shm','data'])await rm(join(out,name),{recursive:true,force:true})
 const report={ok:!failure,passed,failure,errors,out,scope:'Real UI and real HTTP with isolated synthetic SQL and scripted model; no production or model quality claim.'}
 await writeFile(join(out,'results.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2))
}
