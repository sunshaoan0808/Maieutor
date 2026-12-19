import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { QuestionSetCard, readQuestionSets } from './QuestionSetCard'

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  sessionStorage.clear()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
  host.remove()
  sessionStorage.clear()
})

it('keeps a preview in draft mode and retries only uncommitted V2 answers after remount', async () => {
  vi.stubGlobal('IntersectionObserver', undefined)
  const [block] = readQuestionSets([{
    version: 2, action: 'submit_inline', kind: 'question_set', title: '随堂练习',
    block_id: '11111111-2222-4333-8444-555555555555',
    questions: [
      { id: 7, text: '判断', format: 'boolean' },
      { id: 9, text: '复习', format: 'free_text', binding_kind: 'anki_card', requires_self_rating: true },
      { id: 11, text: '未答', format: 'free_text' },
    ],
  }])
  const onAppend = vi.fn(() => true)
  const show = (id: number) => act(async () => {
    root.render(<QuestionSetCard key={id} block={block} userId={1} conversationId={9} messageId={id} onAppend={onAppend} />)
  })
  const button = (label: string) => Array.from(host.querySelectorAll('button')).find(b => b.textContent?.trim() === label)!
  const calls: { question_id: number; attempt_id: string; self_rating?: number }[][] = []
  const send = vi.fn(async (_url: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body))
    calls.push(body.items)
    if (calls.length === 1) throw new Error('中断')
    const results = body.items.map((item: { question_id: number; attempt_id: string }) => {
      if (item.question_id === 9 && calls.length === 2) return { ...item, status: 'failed', committed: false, feedback_error: '仅此题失败' }
      return { ...item, status: 'submitted', committed: true, feedback_text: `反馈${item.question_id}` }
    })
    return Response.json({ ...body, results, committed_count: 1, pending_rating_count: 0, unanswered_question_ids: [11] })
  })
  vi.stubGlobal('fetch', send)
  await show(0)
  expect(button('提交回答')).toBeUndefined()
  expect(button('填入聊天草稿')).toBeDefined()
  await show(21)
  await act(async () => host.querySelector<HTMLButtonElement>('[role="radio"]')!.click())
  const input = host.querySelector('textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, '我的答案')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => host.querySelectorAll<HTMLButtonElement>('[role="group"] button')[2].click())
  const submit = button('提交回答')
  expect(submit).toBeDefined()
  await act(async () => { submit.click(); submit.click() })
  expect(calls).toHaveLength(1)
  expect(calls[0].map(i => i.question_id)).toEqual([7, 9])
  await show(22)
  await show(21)
  await act(async () => button('提交回答').click())
  expect(calls[1]).toEqual(calls[0])
  expect(host.textContent).toContain('反馈7')
  expect(host.textContent).toContain('仅此题失败')
  await show(22)
  await show(21)
  await act(async () => button('提交回答').click())
  expect(calls[2]).toEqual([calls[0][1]])
  expect(calls[2][0].self_rating).toBe(4)
  expect(host.textContent).toContain('反馈7')
  expect(host.textContent).toContain('反馈9')
  expect(button('提交回答').disabled).toBe(true)
  expect(onAppend).not.toHaveBeenCalled()
  await act(async () => button('补充后发送').click())
  expect(onAppend).toHaveBeenCalledWith(expect.stringContaining('我的答案'), expect.any(String))
})

it('reviews the previous classroom answer while typing, and ignores a late review of an older draft', async () => {
  vi.stubGlobal('IntersectionObserver', undefined)
  const [block] = readQuestionSets([{
    version: 2, action: 'submit_inline', kind: 'question_set', title: '随堂短练',
    block_id: '11111111-2222-4333-8444-555555555555',
    questions: [1, 2, 3, 4, 5].map(id => ({ id, text: `解释 ${id}`, format: 'free_text', binding_kind: 'free_ai' })),
  }])
  const finish: Array<() => void> = []
  const send = vi.fn((_url: string, init: RequestInit) => new Promise<Response>(resolve => {
    const [item] = JSON.parse(String(init.body)).items
    finish.push(() => resolve(Response.json({ results: [{ ...item, status: 'submitted', committed: true,
      feedback_text: `讲评：${item.answer_text}` }], committed_count: 1 })))
  }))
  vi.stubGlobal('fetch', send)
  await act(async () => root.render(<QuestionSetCard block={block} userId={1} conversationId={9} messageId={21} onAppend={() => true} />))
  const fields = host.querySelectorAll('textarea')
  const type = async (index: number, answer: string) => act(async () => {
    const field = fields[index]
    field.focus()
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field, answer)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await type(0, '旧解释')
  await type(1, '第二题')
  expect(send).toHaveBeenCalledTimes(1)
  expect(fields[1].disabled).toBe(false)
  await type(0, '新解释')
  await act(async () => fields[1].focus())
  await type(2, '第三题')
  expect(send).toHaveBeenCalledTimes(3)
  for (const i of [2, 1, 0]) await act(async () => finish[i]())
  expect(host.textContent).toContain('讲评：新解释')
  expect(host.textContent).toContain('讲评：第二题')
  expect(host.textContent).not.toContain('讲评：旧解释')
  expect(fields[2].value).toEqual('第三题')
})

it('reports only visible prompts and skips a natural interleave without submitting', async () => {
  let visible!: (target: Element) => void
  const observed: Element[] = []
  vi.stubGlobal('IntersectionObserver', class {
    constructor(cb: (entries: { isIntersecting: boolean; target: Element }[]) => void) {
      visible = target => cb([{ isIntersecting: true, target }])
    }
    observe(target: Element) { observed.push(target) }
    unobserve() {}
    disconnect() {}
  })
  const send = vi.fn(async (_url: string, _init: RequestInit) => Response.json({ ok: true }))
  vi.stubGlobal('fetch', send)
  const [block] = readQuestionSets([{
    version: 2, action: 'submit_inline', kind: 'question_set', title: '回想一下', natural_interleave: true,
    block_id: '11111111-2222-4333-8444-555555555555',
    questions: [{ id: 7, text: '点积', format: 'free_text', binding_kind: 'anki_card' }],
  }])
  await act(async () => root.render(<QuestionSetCard block={block} userId={1} conversationId={9} messageId={21} onAppend={() => true} />))
  expect(send).not.toHaveBeenCalled()
  await act(async () => visible(observed[0]))
  expect(send.mock.calls[0][0]).toBe('/api/coach/question-sets/display')
  expect(JSON.parse(String(send.mock.calls[0][1].body))).toEqual({
    conversation_id: 9, message_id: 21, block_id: block.block_id, version: 2, question_id: 7,
  })
  await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent === '跳过，回到主线')!.click())
  expect(send).toHaveBeenCalledTimes(1)
  expect(host.querySelector('textarea')).toBeNull()
})

it('recovers submitted practice and its feedback on a new tab without another model request', async () => {
  const [block] = readQuestionSets([{
    version: 2, action: 'submit_inline', kind: 'question_set', title: '随堂短练',
    block_id: '11111111-2222-4333-8444-555555555555',
    questions: [{ id: 4, text: '排序为什么不能找回缺失的文档？', format: 'free_text', binding_kind: 'free_ai' }],
    saved_practice: [{ question_id: 4, answer: '不在候选里', attempt_id: 'saved-1', feedback_text: '关键在于候选集合没有改变。' }],
  }])
  await act(async () => root.render(<QuestionSetCard block={block} userId={1} conversationId={9} messageId={21} onAppend={() => true} />))
  expect(host.querySelector('textarea')?.value).toBe('不在候选里')
  expect(host.textContent).toContain('关键在于候选集合没有改变')
  expect(Array.from(host.querySelectorAll('button')).find(b => b.textContent?.trim() === '提交回答')?.disabled).toBe(true)
})

it('acknowledges only the visible feedback for the exact submitted bank item', async () => {
  let visible!: (target: Element) => void
  vi.stubGlobal('IntersectionObserver', class {
    constructor(cb: (entries: { isIntersecting: boolean; target: Element }[]) => void) {
      visible = target => cb([{ isIntersecting: true, target }])
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  })
  const send = vi.fn(async (_url: string, _init: RequestInit) => Response.json({ ok: true }))
  vi.stubGlobal('fetch', send)
  const [block] = readQuestionSets([{
    version: 2, action: 'submit_inline', kind: 'question_set', title: '随堂短练',
    block_id: '11111111-2222-4333-8444-555555555555',
    questions: [{ id: 4, text: '选哪一个？', format: 'single_choice', options: ['甲', '乙'], binding_kind: 'summary_cited' }],
    saved_practice: [{ question_id: 4, answer: '甲', attempt_id: 'shown-4', feedback_text: '核对两个条件。' }],
  }])
  await act(async () => root.render(<QuestionSetCard block={block} userId={1} conversationId={9} messageId={21} onAppend={() => true} />))
  await act(async () => visible(host.querySelector('[data-prompt-id]')!))
  expect(JSON.parse(String(send.mock.calls[0][1].body))).not.toHaveProperty('feedback_attempt_id')
  for (let i = 0; i < 2; i++) await act(async () => visible(host.querySelector('[data-feedback-attempt]')!))
  expect(send).toHaveBeenCalledTimes(2)
  expect(JSON.parse(String(send.mock.calls[1][1].body))).toMatchObject({
    conversation_id: 9, message_id: 21, block_id: block.block_id, version: 2, question_id: 4, feedback_attempt_id: 'shown-4',
  })
})

it('does not mark a single choice completed on an empty receipt and restores the selected answer after retry', async () => {
  vi.stubGlobal('IntersectionObserver', undefined)
  const [block] = readQuestionSets([{
    version: 2, action: 'submit_inline', kind: 'question_set', title: '质数练习',
    block_id: '11111111-2222-4333-8444-555555555555',
    questions: [{ id: 1, text: '哪个是质数？', format: 'single_choice', binding_kind: 'summary_cited', options: ['4', '5', '6'] }],
    source_refs: [{ material_id: 2, chapter_id: 3, question_id: 971, revision: '0123456789abcdef' }],
  }])
  const show = (key: string) => act(async () => root.render(
    <QuestionSetCard key={key} block={block} userId={1} conversationId={9} messageId={21} onAppend={() => false} />,
  ))
  const submit = () => [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '提交回答')!
  const send = vi.fn(async (_url: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body))
    return Response.json({ ...body, committed_count: 1, results: [{ ...body.items[0], status: 'submitted', committed: true, feedback_text: '只被 1 和自身整除' }] })
  }).mockResolvedValueOnce(Response.json({ results: [], committed_count: 0 }))
  vi.stubGlobal('fetch', send)
  await show('first')
  expect(host.textContent).toContain('题目 #971')
  await act(async () => host.querySelectorAll<HTMLButtonElement>('[role="radio"]')[1].click())
  await act(async () => submit().click())
  expect(host.querySelector('[role="alert"]')).not.toBeNull()
  expect(host.textContent).not.toMatch(/已提交|已完成/)
  await act(async () => submit().click())
  const payload = JSON.parse(String(send.mock.calls[1][1].body))
  expect(payload.items[0]).toMatchObject({ answer_text: 'B. 5', question_id: 1 })
  expect(payload).toEqual(JSON.parse(String(send.mock.calls[0][1].body)))
  await show('reopen')
  expect(host.querySelector('[aria-checked="true"]')?.textContent).toContain('5')
  expect(host.textContent).toContain('只被 1 和自身整除')
  expect(submit().disabled).toBe(true)
  expect(send).toHaveBeenCalledTimes(2)
})

it('renders AI-authored single_choice, boolean, and free_text questions and appends formatted answers to draft', async () => {
  const raw = [
    {
      version: 1,
      block_id: '11111111-2222-4333-8444-555555555555',
      kind: 'question_set',
      title: '特征值快速测漏',
      action: 'append_to_draft',
      source_refs: [],
      questions: [
        { id: 1, text: '若 Av = 3v，则 3 称为什么？', format: 'single_choice', options: ['特征值', '秩'] },
        { id: 2, text: '实对称矩阵不同特征值的特征向量正交。', format: 'boolean', options: ['正确', '错误'] },
        { id: 3, text: '用一句话解释相似矩阵为什么特征值相同。', format: 'free_text' },
      ],
    },
  ]
  const blocks = readQuestionSets(raw)
  expect(blocks).toHaveLength(1)

  const onAppend = vi.fn<(text: string, sourceId: string) => boolean>(() => true)
  await act(async () => {
    root.render(
      <QuestionSetCard
        block={blocks[0]}
        userId={1}
        conversationId={9}
        messageId={21}
        onAppend={onAppend}
      />,
    )
  })

  // Click option A on Q1
  const optA = [...host.querySelectorAll<HTMLButtonElement>('button[role="radio"]')].find(b => b.textContent?.includes('特征值'))!
  await act(async () => { optA.click() })
  expect(optA.getAttribute('aria-checked')).toBe('true')

  // Click 正确 on Q2
  const optTrue = [...host.querySelectorAll<HTMLButtonElement>('button[role="radio"]')].find(b => b.textContent?.trim() === '正确')!
  await act(async () => { optTrue.click() })

  // Type answer on Q3
  const textarea = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="第 3 题答案"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set?.call(textarea, '它们共享同一个特征多项式。')
    textarea.dispatchEvent(new Event('input', { bubbles: true }))
    textarea.dispatchEvent(new Event('change', { bubbles: true }))
  })

  // Click 填入聊天草稿
  const fillBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes('填入聊天草稿'))!
  await act(async () => { fillBtn.click() })

  expect(onAppend).toHaveBeenCalledTimes(1)
  const [draft, sourceId] = onAppend.mock.calls[0]
  expect(sourceId).toBe('9:21:11111111-2222-4333-8444-555555555555')
  expect(draft).toContain('A. 特征值')
  expect(draft).toContain('正确')
  expect(draft).toContain('它们共享同一个特征多项式。')

  // Click 清空 clears all answers
  const clearBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === '清空')!
  await act(async () => { clearBtn.click() })
  expect(optA.getAttribute('aria-checked')).toBe('false')
  expect(textarea.value).toBe('')
})
