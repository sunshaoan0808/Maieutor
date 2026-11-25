import test from 'node:test'
import assert from 'node:assert/strict'
import { apply, assistantVisibleText, humanText, safeCard, shouldShowBrief } from '../index.js'

const human = (text, source = 'user') => ({ source: { kind: source }, content: [{ type: 'text', text }] })
const assistant = (text, extra = []) => ({ content: [...extra, { type: 'text', text }] })

function makeFake(fetcher, syncEnabled = false) {
  const hooks = new Map()
  const disposals = []
  const context = {
    on(event, fn) { hooks.set(event, fn) },
    effect(fn) { disposals.push(fn()) },
    logger: { warn() {} },
  }
  const original = globalThis.fetch
  const originalToken = process.env.MNEMOX_MCP_TOKEN
  globalThis.fetch = fetcher
  process.env.MNEMOX_MCP_TOKEN = 'mxp_nonsecret_test_token'
  apply(context, { url: 'http://127.0.0.1:8000/api/mcp', syncEnabled, readTimeoutMs: 1000 })
  return {
    hooks,
    emit(id, type, data) { hooks.get('session/event')({ id }, { type, data }) },
    close() { for (const dispose of disposals) dispose(); globalThis.fetch = original; if (originalToken === undefined) delete process.env.MNEMOX_MCP_TOKEN; else process.env.MNEMOX_MCP_TOKEN = originalToken },
  }
}

function ok(body) { return new Response(JSON.stringify({ result: { isError: false, content: [{ type: 'text', text: JSON.stringify(body) }] } }), { status: 200, headers: { 'Content-Type': 'application/json' } }) }
const tick = () => new Promise(resolve => setTimeout(resolve, 5))

test('only real human text is eligible; exclude injected, attachment, reasoning, and tool calls', () => {
  assert.equal(humanText(human('real question')), 'real question')
  assert.equal(humanText(human('fake', 'maieutor-brief')), null)
  assert.equal(humanText({ source: { kind: 'user' }, content: [{ type: 'text', text: 'attached' }, { type: 'image', data: 'private' }] }), null)
  assert.equal(assistantVisibleText([{ type: 'reasoning', text: 'internal' }, { type: 'text', text: 'visible' }]), 'visible')
  assert.equal(assistantVisibleText([{ type: 'tool-call', name: 'shell', arguments: 'secret' }, { type: 'text', text: 'ignore' }]), null)
})

test('first card is evidence-backed, <=600 chars, with no later casual-chat lookup', async () => {
  const calls = []
  const app = makeFake(async (_url, opts) => { calls.push(JSON.parse(opts.body)); return ok({ has_evidence: true, card: 'Real learning goal '.repeat(80) }) })
  try {
    const request = { agent: { session: { id: 'test-card' } }, messages: [human('Hello')], signal: new AbortController().signal }
    const next = async () => ({ kind: 'enter', messages: request.messages })
    const first = await app.hooks.get('agent/pre-step')(request, next)
    assert.equal(first.kind, 'enter')
    assert.equal(first.messages.length, 2)
    assert.equal(first.messages[0].source.kind, 'maieutor-brief')
    assert.ok(first.messages[0].content[0].text.length <= 600)
    const casual = await app.hooks.get('agent/pre-step')(request, next)
    assert.equal(casual.messages.length, 1)
    assert.equal(calls.length, 1)
    const learning = await app.hooks.get('agent/pre-step')({ ...request, messages: [human('我要复习 RAG')] }, async () => ({kind:'enter',messages:[human('我要复习 RAG')]}))
    assert.equal(learning.messages.length, 2)
    assert.equal(calls.length, 2)
    assert.equal(calls[0].params.name, 'get_today_brief')
    assert.equal(calls[0].params._meta['openai/session'], 'dsh:test-card')
  } finally { app.close() }
})

test('zero evidence or offline card generation does not inject fabricated information', async () => {
  const app = makeFake(async () => ok({ has_evidence: false, card: 'guess' }))
  try {
    const input = human('I have a question')
    const result = await app.hooks.get('agent/pre-step')({agent:{session:{id:'not-evidence'}},messages:[input],signal:new AbortController().signal},async()=>({kind:'enter',messages:[input]}))
    assert.equal(result.messages.length, 1)
  } finally { app.close() }
  assert.equal(safeCard({has_evidence:true,card:' '.repeat(900)}), null)
  assert.equal(shouldShowBrief(false,'just saying hi'), false)
  assert.equal(shouldShowBrief(false,'LangGraph 是什么'), true)
})

test('sync off never makes a network request from turn/end', async () => {
  let count = 0
  const app = makeFake(async () => { count++; return ok({status:'ok',continuity:'verified'}) }, false)
  try {
    app.emit('one', 'turn/start', {turn:1})
    app.emit('one', 'user/message', human('hi'))
    app.emit('one', 'assistant/message', {turn:1, step:1, message:assistant('hello')})
    app.emit('one', 'turn/end', {turn:1,reason:{kind:'completed'}})
    await tick()
    assert.equal(count,0)
  } finally { app.close() }
})

test('sync completed turn only once: remove tools, thoughts, injected prompts and interrupted turns', async () => {
  const uploads = []
  const app = makeFake(async (_url, opts) => { uploads.push(JSON.parse(opts.body)); return ok({status:'ok',continuity:'verified'}) }, true)
  try {
    app.emit('a', 'turn/start', {turn:1})
    app.emit('a', 'user/message', human('What is an Agent?'))
    app.emit('a', 'user/message', human('injected private', 'maieutor-brief'))
    app.emit('a', 'assistant/message', {turn:1,step:1,message:assistant('tool pending', [{type:'tool-call', name:'curl', arguments:'secret'}])})
    app.emit('a', 'assistant/message', {turn:1,step:2,message:assistant('An agent uses tools.', [{type:'reasoning',text:'hidden chain'}])})
    app.emit('a', 'turn/end', {turn:1,reason:{kind:'completed'}})
    app.emit('a', 'turn/end', {turn:1,reason:{kind:'completed'}})
    await tick()
    assert.equal(uploads.length,1)
    assert.equal(uploads[0].params.name,'sync_conversation')
    assert.deepEqual(uploads[0].params.arguments.turns,[{user:'What is an Agent?',assistant:'An agent uses tools.'}])
    assert.ok(!JSON.stringify(uploads).includes('secret'))
    assert.ok(!JSON.stringify(uploads).includes('hidden chain'))
    assert.ok(!JSON.stringify(uploads).includes('injected private'))
    app.emit('a', 'turn/start', {turn:2})
    app.emit('a', 'user/message', human('Interrupted user'))
    app.emit('a', 'assistant/message', {turn:2,step:1,message:assistant('partial answer'),interrupted:true})
    app.emit('a', 'turn/end', {turn:2,reason:{kind:'aborted'}})
    await tick()
    assert.equal(uploads.length,1)
  } finally { app.close() }
})

test('transient network failure retains the pending exchange and sends it once after next turn', async () => {
  const uploaded = []
  let failed = false
  const app = makeFake(async (_url, opts) => {
    if (!failed) {failed = true; throw new Error('offline')}
    uploaded.push(JSON.parse(opts.body)); return ok({status:'ok',continuity:'verified'})
  }, true)
  try {
    app.emit('retry', 'turn/start', {turn:1})
    app.emit('retry', 'user/message', human('Q1'))
    app.emit('retry', 'assistant/message', {turn:1,step:1,message:assistant('A1')})
    app.emit('retry', 'turn/end', {turn:1,reason:{kind:'completed'}})
    await tick()
    app.emit('retry', 'turn/start', {turn:2})
    app.emit('retry', 'user/message', human('Q2'))
    app.emit('retry', 'assistant/message', {turn:2,step:1,message:assistant('A2')})
    app.emit('retry', 'turn/end', {turn:2,reason:{kind:'completed'}})
    await tick()
    assert.equal(uploaded.length,1)
    assert.deepEqual(uploaded[0].params.arguments.turns,[{user:'Q1',assistant:'A1'},{user:'Q2',assistant:'A2'}])
  } finally { app.close() }
})

test('incremental turn sync always sends the last acknowledged pair as the continuity anchor', async () => {
  const requests = []
  const app = makeFake(async (_url, opts) => { requests.push(JSON.parse(opts.body)); return ok({status:'ok',continuity:'verified'}) }, true)
  try {
    for (let turn = 1; turn <= 3; turn++) {
      app.emit('anchor-session', 'turn/start', {turn})
      app.emit('anchor-session', 'user/message', human(`Question ${turn}`))
      app.emit('anchor-session', 'assistant/message', {turn, step: 1, message: assistant(`Answer ${turn}`)})
      app.emit('anchor-session', 'turn/end', {turn, reason:{kind:'completed'}})
      await tick()
    }
    assert.equal(requests.length, 3)
    const pairs = requests.map(req => req.params.arguments.turns)
    assert.deepEqual(pairs[0], [{user:'Question 1',assistant:'Answer 1'}])
    assert.deepEqual(pairs[1], [
      {user:'Question 1',assistant:'Answer 1'}, {user:'Question 2',assistant:'Answer 2'},
    ])
    assert.deepEqual(pairs[2], [
      {user:'Question 2',assistant:'Answer 2'}, {user:'Question 3',assistant:'Answer 3'},
    ])
  } finally { app.close() }
})

test('an unverified server response never acknowledges or discards queued turns', async () => {
  const requests = []
  const app = makeFake(async (_url, opts) => {
    requests.push(JSON.parse(opts.body))
    return ok({status:'ok',continuity: requests.length === 1 ? 'unverified' : 'verified'})
  }, true)
  try {
    app.emit('gap-session', 'turn/start', {turn:1})
    app.emit('gap-session', 'user/message', human('Q1'))
    app.emit('gap-session', 'assistant/message', {turn:1,step:1,message:assistant('A1')})
    app.emit('gap-session', 'turn/end', {turn:1,reason:{kind:'completed'}})
    await tick()
    app.emit('gap-session', 'turn/start', {turn:2})
    app.emit('gap-session', 'user/message', human('Q2'))
    app.emit('gap-session', 'assistant/message', {turn:2,step:1,message:assistant('A2')})
    app.emit('gap-session', 'turn/end', {turn:2,reason:{kind:'completed'}})
    await tick()
    assert.deepEqual(requests.at(-1).params.arguments.turns, [
      {user:'Q1',assistant:'A1'}, {user:'Q2',assistant:'A2'},
    ])
  } finally { app.close() }
})
