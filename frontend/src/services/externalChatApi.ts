import { apiFetch } from './apiClient'
import { captureApiSession, type ApiSessionScope } from './sessionScope'

export type ExternalChatMemorySource = 'internal' | 'mcp'

export interface ExternalChatSettings {
  memory_source: ExternalChatMemorySource
}

const SETTINGS_PATH = '/api/external-chat/settings'

function settingsFrom(value: ExternalChatSettings): ExternalChatSettings {
  if (!value || (value.memory_source !== 'internal' && value.memory_source !== 'mcp')) {
    throw new Error('服务器返回了无法识别的记忆来源，请刷新后重试。')
  }
  return value
}

export async function getExternalChatSettings(
  signal?: AbortSignal,
  session: ApiSessionScope = captureApiSession(),
): Promise<ExternalChatSettings> {
  const value = await apiFetch<ExternalChatSettings>(SETTINGS_PATH, { signal }, session)
  session.assertActive()
  return settingsFrom(value)
}

/** Changes future sync processing only; never replays or re-extracts old chats. */
export async function setExternalChatMemorySource(
  memorySource: ExternalChatMemorySource,
  session: ApiSessionScope = captureApiSession(),
): Promise<ExternalChatSettings> {
  const value = await apiFetch<ExternalChatSettings>(SETTINGS_PATH, {
    method: 'PUT',
    body: JSON.stringify({ memory_source: memorySource }),
  }, session)
  session.assertActive()
  return settingsFrom(value)
}
