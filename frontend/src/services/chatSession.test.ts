import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearChatSessionSelections } from './chatSession'

afterEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
})

describe('clearChatSessionSelections', () => {
  it('clears persisted active project and conversation keys while keeping unrelated keys', () => {
    localStorage.setItem('chat_activeProjectId', '7')
    localStorage.setItem('chat_activeConversationId', '42')
    localStorage.setItem('theme', 'dark')

    clearChatSessionSelections()

    expect(localStorage.getItem('chat_activeProjectId')).toBeNull()
    expect(localStorage.getItem('chat_activeConversationId')).toBeNull()
    expect(localStorage.getItem('theme')).toBe('dark')
  })

  it('does not throw when storage access fails and still attempts remaining keys', () => {
    localStorage.setItem('chat_activeProjectId', '7')
    localStorage.setItem('chat_activeConversationId', '42')
    const originalRemove = Storage.prototype.removeItem
    const removeSpy = vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(function (this: Storage, key: string) {
      if (key === 'chat_activeProjectId') {
        throw new DOMException('Storage disabled', 'SecurityError')
      }
      return originalRemove.call(this, key)
    })

    expect(() => clearChatSessionSelections()).not.toThrow()
    expect(removeSpy).toHaveBeenCalledWith('chat_activeProjectId')
    expect(removeSpy).toHaveBeenCalledWith('chat_activeConversationId')
    expect(localStorage.getItem('chat_activeConversationId')).toBeNull()
  })
})
