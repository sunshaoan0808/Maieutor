import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { toast } from '../../ui'
import { GenerateDialog } from './CardDialogs'

let root: Root
const send = vi.fn<typeof fetch>()
const created = vi.fn()
const first = { id: 1, front: '什么是速率？', back: '路程与时间之比' }
const second = { id: 2, front: '什么是动量？', back: '质量与速度的乘积' }

function fill(id: string, value: string) {
  const input = document.getElementById(id)!
  act(() => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

async function click(label: string) {
  const button = [...document.querySelectorAll('button')].find(b => b.textContent?.trim() === label)
  expect(button, label).toBeTruthy()
  await act(async () => button!.click())
}

function request(i: number) {
  const [url, init] = send.mock.calls[i]
  expect(url).toBe('/api/anki/cards/ai-generate')
  const key = new Headers(init?.headers).get('Idempotency-Key')
  expect(key).toBeTruthy()
  return { key, data: JSON.parse(String(init?.body)) }
}

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('fetch', send)
  vi.spyOn(toast, 'success').mockReturnValue('success')
  vi.spyOn(toast, 'warning').mockReturnValue('warning')
  root = createRoot(document.createElement('div'))
  act(() => root.render(<GenerateDialog open onOpenChange={vi.fn()} onCreated={created} />))
  fill('gen-topic', '力学')
  fill('gen-count', '2')
  fill('gen-source', '讲义内容')
})

afterEach(() => {
  act(() => root.unmount())
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  send.mockReset()
  created.mockClear()
})

it('keeps the partial preview and retries only the missing batch after a lost response', async () => {
  send.mockResolvedValueOnce(Response.json({ status: 'partial', requested: 2, created: 1, remaining: 1, cards: [first] }))
    .mockRejectedValueOnce(new TypeError('offline'))
    .mockResolvedValueOnce(Response.json({ status: 'complete', requested: 1, created: 1, remaining: 0, cards: [second] }))

  await click('生成')
  expect(document.body.textContent).toContain('生成了 1 / 2 张卡')
  expect(toast.success).not.toHaveBeenCalled()
  expect(created).toHaveBeenCalledWith([first])
  await click('补齐剩余 1 张')
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('暂时连不上服务器')
  expect(document.body.textContent).toContain(first.front)
  expect(created).toHaveBeenCalledTimes(1)
  expect(request(1).key).not.toBe(request(0).key)
  expect(request(1).data).toMatchObject({ topic: '力学', source_text: '讲义内容', count: 1, avoid_fronts: [first.front] })
  await click('补齐剩余 1 张')
  expect(request(2)).toEqual(request(1))
  expect(document.body.textContent).toContain(first.front)
  expect(document.body.textContent).toContain(second.front)
  expect(document.body.textContent).not.toContain('补齐')
  expect(created).toHaveBeenLastCalledWith([second])
  expect(toast.success).toHaveBeenCalledWith('已生成 2 张卡')
})

it('keeps input, distinguishes empty from failed, and never reports zero new cards as success', async () => {
  send.mockResolvedValueOnce(Response.json({ status: 'empty', requested: 2, created: 0, remaining: 2, cards: [] }))
    .mockResolvedValueOnce(Response.json({ detail: 'AI 返回的卡片格式有误，请重试。' }, { status: 502 }))
    .mockResolvedValueOnce(Response.json({ status: 'complete', requested: 2, created: 2, remaining: 0, cards: [first, second] }))

  await click('生成')
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('没有新增卡片')
  expect((document.getElementById('gen-source') as HTMLTextAreaElement).value).toBe('讲义内容')
  await click('重试')
  expect(request(1).key).not.toBe(request(0).key)
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('卡片格式有误')
  expect(created).not.toHaveBeenCalled()
  expect(toast.success).not.toHaveBeenCalled()
  fill('gen-source', '补充后的内容')
  await click('重试')
  expect(request(2).key).not.toBe(request(1).key)
  expect(request(2).data.source_text).toBe('补充后的内容')
  expect(created).toHaveBeenCalledWith([first, second])
  expect(toast.success).toHaveBeenCalledTimes(1)
})

it('does not report a count that is inconsistent with the returned cards', async () => {
  send.mockResolvedValueOnce(Response.json({ status: 'complete', requested: 2, created: 2, remaining: 0, cards: [] }))
  await click('生成')
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('操作未确认')
  expect(created).not.toHaveBeenCalled()
  expect(toast.success).not.toHaveBeenCalled()
})
