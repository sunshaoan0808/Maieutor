import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getExternalChatSettings, setExternalChatMemorySource } from './externalChatApi'
import { captureApiSession, setApiSessionUser } from './sessionScope'

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }))
vi.mock('./apiClient', () => api)

beforeEach(() => { vi.clearAllMocks(); setApiSessionUser(1) })
afterEach(() => setApiSessionUser(null))

describe('external chat settings', () => {
  it('reads the server choice with cancellation and account scope', async () => {
    api.apiFetch.mockResolvedValue({ memory_source: 'mcp' })
    const abort = new AbortController()
    await expect(getExternalChatSettings(abort.signal)).resolves.toEqual({ memory_source: 'mcp' })
    expect(api.apiFetch).toHaveBeenCalledWith('/api/external-chat/settings', { signal: abort.signal },
      expect.objectContaining({ userId: 1 }))
  })

  it.each(['internal', 'mcp'] as const)('only saves the %s setting, without resyncing or reprocessing history', async source => {
    api.apiFetch.mockResolvedValue({ memory_source: source })
    await expect(setExternalChatMemorySource(source)).resolves.toEqual({ memory_source: source })
    expect(api.apiFetch).toHaveBeenCalledTimes(1)
    expect(api.apiFetch).toHaveBeenCalledWith('/api/external-chat/settings', {
      method: 'PUT', body: JSON.stringify({ memory_source: source }),
    }, expect.objectContaining({ userId: 1 }))
  })

  it('rejects unsupported server choices instead of silently displaying the default', async () => {
    api.apiFetch.mockResolvedValue({ memory_source: 'unknown' })
    await expect(getExternalChatSettings()).rejects.toThrow('无法识别的记忆来源')
  })

  it.each(['read', 'save'])('rejects a delayed %s response after account change', async action => {
    let resolve!: (value: unknown) => void
    api.apiFetch.mockReturnValueOnce(new Promise(r => { resolve = r }))
    const session = captureApiSession()
    const pending = action === 'read' ? getExternalChatSettings(undefined, session)
      : setExternalChatMemorySource('mcp', session)
    setApiSessionUser(2)
    resolve({ memory_source: 'mcp' })
    await expect(pending).rejects.toThrow('登录会话已变化')
  })
})
