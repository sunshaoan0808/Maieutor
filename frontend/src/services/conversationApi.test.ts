import { afterEach, describe, expect, it, vi } from 'vitest'
import { getConversation } from './conversationApi'

function message(id: number) {
  return { id, role: id % 2 ? 'assistant' : 'user', content: `m${id}`, image_data: null, created_at: '' }
}

function stubConversation(total: number) {
  const fetchMock = vi.fn(async (url: string) => {
    const params = new URL(url, 'http://localhost').searchParams
    const offset = Number(params.get('offset'))
    const limit = Number(params.get('limit'))
    const messages = Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, i) => message(offset + i))
    return new Response(JSON.stringify({ id: 1, title: 't', messages, total_messages: total }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('getConversation', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('loads every page so long conversations keep their newest messages', async () => {
    const fetchMock = stubConversation(1200)

    const detail = await getConversation(1)

    expect(detail.messages).toHaveLength(1200)
    expect(detail.messages[0].content).toBe('m0')
    expect(detail.messages[1199].content).toBe('m1199')
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      '/api/conversations/1?limit=500&offset=0',
      '/api/conversations/1?limit=500&offset=500',
      '/api/conversations/1?limit=500&offset=1000',
    ])
  })

  it('makes a single request for a short conversation', async () => {
    const fetchMock = stubConversation(4)

    const detail = await getConversation(1)

    expect(detail.messages.map(m => m.content)).toEqual(['m0', 'm1', 'm2', 'm3'])
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
