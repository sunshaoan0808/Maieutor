const CHAT_SESSION_SELECTION_KEYS = [
  'chat_activeProjectId',
  'chat_activeConversationId',
] as const

/**
 * Clear persisted Coach project/conversation selections on logout or account switch.
 * Swallows storage errors so auth teardown is never blocked.
 */
export function clearChatSessionSelections(): void {
  for (const key of CHAT_SESSION_SELECTION_KEYS) {
    try {
      localStorage.removeItem(key)
    } catch {
      /* storage may be unavailable */
    }
  }
}
