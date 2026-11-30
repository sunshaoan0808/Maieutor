import { beforeEach, expect, it, vi } from 'vitest'
import { apiFetch } from './apiClient'
import { probeProviderConnection, probeProviderModels, searchProviderModels, testProvider } from './aiSettingsApi'

vi.mock('./apiClient', () => ({ apiFetch: vi.fn() }))
beforeEach(() => vi.mocked(apiFetch).mockReset())

it('passes client abort signals to each connection test and model-discovery transport without serializing them', async () => {
  const { signal } = new AbortController()
  const config = { base_url: 'https://example.test/v1', model: 'test-model' }
  await testProvider('relay', config, signal)
  await probeProviderConnection(config, signal)
  await probeProviderModels(config, signal)
  await searchProviderModels('relay', config, signal)
  expect(vi.mocked(apiFetch).mock.calls.map(([url]) => url)).toEqual([
    '/api/ai-settings/test/relay',
    '/api/ai-settings/probe/test',
    '/api/ai-settings/probe/models',
    '/api/ai-settings/relay/models/search',
  ])
  for (const [, options] of vi.mocked(apiFetch).mock.calls) {
    expect(options).toMatchObject({ signal, method: 'POST', quiet: true, providerErrors: true })
    expect(JSON.parse(options!.body as string)).toEqual(config)
  }
})
