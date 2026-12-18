import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  PENDING_COACH_IMAGES_KEY,
  clearChatSessionSelections,
  consumePendingCoachImages,
  stagePendingCoachImages,
} from './chatSession'

afterEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
  sessionStorage.clear()
})

describe('clearChatSessionSelections', () => {
  it('clears persisted active project, conversation keys, and pending coach images while keeping unrelated keys', () => {
    localStorage.setItem('chat_activeProjectId', '7')
    localStorage.setItem('chat_activeConversationId', '42')
    localStorage.setItem('theme', 'dark')
    sessionStorage.setItem(PENDING_COACH_IMAGES_KEY, JSON.stringify({ userId: 7, images: ['data:image/png;base64,abc'] }))
    sessionStorage.setItem('unrelated_session_key', 'keep')

    clearChatSessionSelections()

    expect(localStorage.getItem('chat_activeProjectId')).toBeNull()
    expect(localStorage.getItem('chat_activeConversationId')).toBeNull()
    expect(localStorage.getItem('theme')).toBe('dark')
    expect(sessionStorage.getItem(PENDING_COACH_IMAGES_KEY)).toBeNull()
    expect(sessionStorage.getItem('unrelated_session_key')).toBe('keep')
  })

  it('does not throw when storage access fails and still attempts remaining keys', () => {
    localStorage.setItem('chat_activeProjectId', '7')
    localStorage.setItem('chat_activeConversationId', '42')
    sessionStorage.setItem(PENDING_COACH_IMAGES_KEY, 'stale')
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
    expect(removeSpy).toHaveBeenCalledWith(PENDING_COACH_IMAGES_KEY)
    expect(localStorage.getItem('chat_activeConversationId')).toBeNull()
    expect(sessionStorage.getItem(PENDING_COACH_IMAGES_KEY)).toBeNull()
  })
})

describe('pending coach images user scoping', () => {
  it('returns staged data-url images only for the matching user and consumes them once', () => {
    stagePendingCoachImages(['data:image/png;base64,AAA', 'https://evil.example/x.png'], 11)

    expect(consumePendingCoachImages(11)).toEqual(['data:image/png;base64,AAA'])
    expect(sessionStorage.getItem(PENDING_COACH_IMAGES_KEY)).toBeNull()
    expect(consumePendingCoachImages(11)).toEqual([])
  })

  it('rejects and clears images staged by a different account or untagged legacy arrays', () => {
    stagePendingCoachImages(['data:image/jpeg;base64,BBB'], 11)
    expect(consumePendingCoachImages(22)).toEqual([])
    expect(sessionStorage.getItem(PENDING_COACH_IMAGES_KEY)).toBeNull()

    sessionStorage.setItem(PENDING_COACH_IMAGES_KEY, JSON.stringify(['data:image/png;base64,LEGACY']))
    expect(consumePendingCoachImages(22)).toEqual([])
    expect(sessionStorage.getItem(PENDING_COACH_IMAGES_KEY)).toBeNull()
  })
})
