import type { AIProvider } from '../../services/aiSettingsApi'

export const CHAT_MODEL_STORAGE_KEY = 'chat_model_override'
export const CHAT_WEB_SEARCH_STORAGE_KEY = 'coach_turn_web_search'
export const CHAT_REASONING_EFFORT_STORAGE_KEY = 'mx_chat_depth_level'
export const CHAT_MODEL_CHANGE_EVENT = 'mnemox-chat-model-changed'
export const CHAT_REASONING_EFFORT_CHANGE_EVENT = 'mnemox-chat-reasoning-effort-changed'

export type ReasoningEffort = 'low' | 'medium' | 'high' | 'xhigh' | 'max'

export interface ReasoningEffortOption {
  value: ReasoningEffort
  shortLabel: string
  label: string
}

export const REASONING_EFFORT_OPTIONS: readonly ReasoningEffortOption[] = [
  { value: 'low', shortLabel: 'low', label: '轻量' },
  { value: 'medium', shortLabel: 'med', label: '均衡' },
  { value: 'high', shortLabel: 'high', label: '深入' },
  { value: 'xhigh', shortLabel: 'xhigh', label: '极深' },
  { value: 'max', shortLabel: 'max', label: '拉满' },
] as const

export const DEFAULT_REASONING_EFFORT_INDEX = 1

export function indexToReasoningEffort(index: number): ReasoningEffort {
  const clamped = Math.max(0, Math.min(REASONING_EFFORT_OPTIONS.length - 1, Math.round(index)))
  return REASONING_EFFORT_OPTIONS[clamped].value
}

export function reasoningEffortToIndex(effort: ReasoningEffort): number {
  const idx = REASONING_EFFORT_OPTIONS.findIndex((item) => item.value === effort)
  return idx >= 0 ? idx : DEFAULT_REASONING_EFFORT_INDEX
}

export function readStoredReasoningEffortIndex(): number {
  try {
    const raw = localStorage.getItem(CHAT_REASONING_EFFORT_STORAGE_KEY)
    if (raw === null) return DEFAULT_REASONING_EFFORT_INDEX
    const byValue = REASONING_EFFORT_OPTIONS.findIndex((item) => item.value === raw)
    if (byValue >= 0) return byValue
    const parsed = Number.parseInt(raw, 10)
    if (Number.isFinite(parsed) && parsed >= 0 && parsed < REASONING_EFFORT_OPTIONS.length) {
      return parsed
    }
  } catch {
    /* ignore storage errors */
  }
  return DEFAULT_REASONING_EFFORT_INDEX
}

export function readStoredReasoningEffort(): ReasoningEffort {
  return indexToReasoningEffort(readStoredReasoningEffortIndex())
}

export function writeStoredReasoningEffortIndex(index: number): void {
  const clamped = Math.max(0, Math.min(REASONING_EFFORT_OPTIONS.length - 1, Math.round(index)))
  try {
    localStorage.setItem(CHAT_REASONING_EFFORT_STORAGE_KEY, String(clamped))
  } catch {
    /* ignore storage errors */
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(CHAT_REASONING_EFFORT_CHANGE_EVENT, { detail: { index: clamped } }))
  }
}

export function getSelectableChatProviders(providers: AIProvider[]) {
  return providers.filter((provider) => provider.enabled && Boolean(provider.api_key_masked))
}

export function getProviderModels(provider: AIProvider) {
  return Array.from(new Set([provider.model, ...(provider.available_models || [])].filter(Boolean)))
}

export function parseChatModelOverride(value: string) {
  if (!value || value === '__route__' || !value.includes('::')) {
    return { providerName: undefined, model: undefined }
  }
  const [providerName, ...modelParts] = value.split('::')
  const model = modelParts.join('::')
  if (!providerName || !model) return { providerName: undefined, model: undefined }
  return { providerName, model }
}

export function readStoredChatModelOverride(): string {
  try {
    return localStorage.getItem(CHAT_MODEL_STORAGE_KEY) || '__route__'
  } catch {
    return '__route__'
  }
}

export function hasStoredChatModelOverride(): boolean {
  try {
    return localStorage.getItem(CHAT_MODEL_STORAGE_KEY) !== null
  } catch {
    return false
  }
}

export function writeStoredChatModelOverride(value: string): void {
  const next = value || '__route__'
  try {
    localStorage.setItem(CHAT_MODEL_STORAGE_KEY, next)
  } catch {
    /* ignore storage errors */
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(CHAT_MODEL_CHANGE_EVENT, { detail: { value: next } }))
  }
}

export function getStoredChatModelSelection(): { providerName?: string; model?: string } {
  return parseChatModelOverride(readStoredChatModelOverride())
}

export function readStoredChatWebSearch(): boolean {
  try {
    const saved = localStorage.getItem(CHAT_WEB_SEARCH_STORAGE_KEY)
    if (saved === '0') return false
    if (saved === '1') return true
  } catch {
    /* ignore storage errors */
  }
  return true
}

export function isModelUnavailable(provider: AIProvider | undefined, model: string): boolean {
  return provider?.model_statuses?.[model]?.status === 'unavailable'
}
