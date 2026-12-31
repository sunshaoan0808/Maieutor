const CHAT_SESSION_SELECTION_KEYS = [
  'chat_activeProjectId',
  'chat_activeConversationId',
] as const

export const PENDING_COACH_IMAGES_KEY = 'mx_pending_coach_images'

interface PendingCoachImagesPayload {
  userId: number
  images: string[]
}

/**
 * Stage captured material images for immediate handoff to CoachPage, scoped to
 * the active user so another account on the same browser tab cannot read them.
 */
export function stagePendingCoachImages(
  images: readonly string[],
  userId: number | null | undefined,
): void {
  try {
    if (typeof userId !== 'number' || !Number.isSafeInteger(userId) || userId <= 0) {
      sessionStorage.removeItem(PENDING_COACH_IMAGES_KEY)
      return
    }
    const valid = images.filter(
      (u): u is string => typeof u === 'string' && u.startsWith('data:image/'),
    )
    if (!valid.length) {
      sessionStorage.removeItem(PENDING_COACH_IMAGES_KEY)
      return
    }
    const payload: PendingCoachImagesPayload = { userId, images: valid }
    sessionStorage.setItem(PENDING_COACH_IMAGES_KEY, JSON.stringify(payload))
  } catch {
    /* storage may be unavailable */
  }
}

/**
 * Read and immediately clear pending Coach handoff images, returning them only
 * when they belong to the currently authenticated user.
 */
export function consumePendingCoachImages(
  currentUserId: number | null | undefined,
): string[] {
  try {
    const raw = sessionStorage.getItem(PENDING_COACH_IMAGES_KEY)
    sessionStorage.removeItem(PENDING_COACH_IMAGES_KEY)
    if (!raw || typeof currentUserId !== 'number' || !Number.isSafeInteger(currentUserId) || currentUserId <= 0) {
      return []
    }
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return []
    }
    const candidate = parsed as Partial<PendingCoachImagesPayload>
    if (candidate.userId !== currentUserId || !Array.isArray(candidate.images)) {
      return []
    }
    return candidate.images.filter(
      (u): u is string => typeof u === 'string' && u.startsWith('data:image/'),
    )
  } catch {
    return []
  }
}

/**
 * Clear persisted Coach project/conversation selections and staged handoff
 * images on logout or account switch. Swallows storage errors so auth teardown
 * is never blocked.
 */
export function clearChatSessionSelections(): void {
  for (const key of CHAT_SESSION_SELECTION_KEYS) {
    try {
      localStorage.removeItem(key)
    } catch {
      /* storage may be unavailable */
    }
  }
  try {
    sessionStorage.removeItem(PENDING_COACH_IMAGES_KEY)
  } catch {
    /* storage may be unavailable */
  }
}
