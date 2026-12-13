import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'

import { DeepreadRunButton } from './DeepreadRunButton'

let root: Root | null = null
let host: HTMLDivElement | null = null

afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  root = null
  host = null
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function mount(node: React.ReactElement) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  act(() => root!.render(node))
  return host
}

function button(re: RegExp) {
  return Array.from(host!.querySelectorAll('button')).find(b => re.test(b.textContent || '')) ?? null
}

async function waitFor(check: () => boolean, label: string) {
  for (let i = 0; i < 60; i += 1) {
    if (check()) return
    await act(async () => {
      await new Promise(r => setTimeout(r, 20))
    })
  }
  throw new Error(`timeout: ${label}`)
}

function sseBody(events: object[]) {
  const payload = events.map(e => `data: ${JSON.stringify(e)}\n\n`).join('') + 'data: [DONE]\n\n'
  let sent = false
  return {
    getReader: () => ({
      read: async () => {
        if (sent) return { done: true, value: undefined }
        sent = true
        return { done: false, value: new TextEncoder().encode(payload) }
      },
    }),
  }
}

it('三档可选，跑完显示笔记落库与正文预览', async () => {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    body: sseBody([
      { type: 'start', stage: 'deepread', total: 3, mode: 'concat' },
      { type: 'progress', stage: 'deepread', done: 2, total: 3 },
      { type: 'note', note: { id: 12, title: '《SMT》精读笔记（concat）' } },
      { type: 'final', content: '本段要点：贴装工艺三段温区。' },
    ]),
  })
  vi.stubGlobal('fetch', fetchMock)

  mount(<DeepreadRunButton materialId={9} title="SMT 主教材" />)
  act(() => button(/全书精读/)!.click())

  const radios = Array.from(host!.querySelectorAll('[role="radio"]'))
  expect(radios.map(r => (r.textContent || '').slice(0, 2))).toEqual(['单段', '连读', '汇总'])
  expect(radios[1].getAttribute('aria-checked')).toBe('true')

  act(() => button(/开始精读/)!.click())
  await waitFor(() => (host!.textContent || '').includes('精读笔记'), '笔记标题')

  expect(host!.textContent).toContain('贴装工艺三段温区')
  expect(fetchMock).toHaveBeenCalledWith('/api/deepread/9?mode=concat', expect.objectContaining({ method: 'POST' }))
})

it('流里报错要显示原因，不假装成功', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: true,
      body: sseBody([{ type: 'error', message: '精读失败：模型没有返回内容' }]),
    }),
  )
  mount(<DeepreadRunButton materialId={9} title="SMT 主教材" />)
  act(() => button(/全书精读/)!.click())
  act(() => button(/开始精读/)!.click())
  await waitFor(() => (host!.textContent || '').includes('模型没有返回内容'), '错误提示')
})

it('打开面板命中缓存时只发 GET，不触发 SSE 重跑', async () => {
  const fetchMock = vi.fn().mockImplementation((_url: string, init?: RequestInit) => {
    if (init?.method === 'GET') {
      return Promise.resolve({
        ok: true,
        json: async () => ({
          note_id: 42,
          title: '《SMT》精读笔记（concat）',
          content: '# 已生成成品\n\n直接复用，不重跑模型。',
          mode: 'concat',
          created_at: '2026-12-10T10:00:00Z',
          calls: 9,
          failed: 0,
          stale: false,
        }),
      })
    }
    return Promise.resolve({ ok: true, body: sseBody([]) })
  })
  vi.stubGlobal('fetch', fetchMock)

  mount(<DeepreadRunButton materialId={9} title="SMT 主教材" />)
  act(() => button(/全书精读/)!.click())
  await waitFor(() => (host!.textContent || '').includes('直接复用，不重跑模型'), '缓存正文')

  expect(host!.textContent).toContain('重新生成')
  expect(host!.textContent).toContain('复制')
  const methods = fetchMock.mock.calls.map(call => call[1]?.method ?? 'GET')
  expect(methods).toEqual(['GET'])
  expect(fetchMock).not.toHaveBeenCalledWith(
    expect.stringContaining('/api/deepread/9?mode='),
    expect.objectContaining({ method: 'POST' }),
  )
})
