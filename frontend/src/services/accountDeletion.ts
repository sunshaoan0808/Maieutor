import Dexie from 'dexie'
import { closeStudyDatabase, studyDatabaseName } from '../db/studyDb'
import { clearSavedLogin } from './desktopAuth'

const GLOBAL_SESSION_KEYS = new Set([
  'chat_activeProjectId',
  'chat_activeConversationId',
  'mx_sidebar_expanded_projects',
  'mnemox.offline-session-user',
])

function matchesUserScopedSegment(key: string, prefix: string, uid: string): boolean {
  return key === `${prefix}${uid}` || key.startsWith(`${prefix}${uid}:`)
}

function shouldPurgeKey(key: string, uid: string, isSessionStorage: boolean): boolean {
  if (GLOBAL_SESSION_KEYS.has(key)) return true

  // Account-scoped keys strictly matching the deleted user's ID
  if (
    matchesUserScopedSegment(key, 'pomodoro-storage:user:', uid)
    || matchesUserScopedSegment(key, 'mnemox_pomodoro_focus_tasks:user:', uid)
    || matchesUserScopedSegment(key, 'mnemox_pomodoro_task_sets:user:', uid)
    || key === `mx_orb_said:${uid}`
    || key === `mx_orb_appearance:${uid}`
    || key === `mx_review_delivery:${uid}`
    || key === `mnemox_onboarding_dismissed_${uid}`
    || key === `mnemox.today.taskLimit.${uid}`
    || key.startsWith(`mx_quickchat:${uid}:`)
    || key.startsWith(`mx_composer_draft:u${uid}:`)
    || key.startsWith(`mx_friction_optout:${uid}:`)
    || key.startsWith(`mx_coach_hooks_muted:${uid}:`)
    || key.startsWith(`mnemox.review-attempt:${uid}:`)
    || key.startsWith(`mnemox.question-answers:${uid}:`)
    || key.startsWith(`mnemox.study-detach:${uid}:`)
    || key.startsWith(`mnemox.chapter-quiz:user:${uid}:`)
    || key.startsWith(`mnemox.eval-attempt:${uid}:`)
    || key.startsWith(`mnemox.eval-draft:${uid}:`)
    || key.startsWith(`mnemox.interview-check:${uid}:`)
    || key.startsWith(`mnemox.plan-draft.${uid}.`)
  ) {
    return true
  }

  // Unscoped local note drafts for the active deleted account
  if (key.startsWith('mnemox_note_draft:')) return true

  // Tab-local sessionStorage entries that are not scoped to another userId
  if (
    isSessionStorage
    && key.startsWith('mnemox_')
    && !/:user:\d+(?::|$)/.test(key)
    && !/^mnemox_onboarding_dismissed_\d+$/.test(key)
  ) {
    return true
  }

  return false
}

export async function purgeDeletedAccountLocalData(user: { id: number; created_at: string }): Promise<void> {
  closeStudyDatabase()
  await Dexie.delete(studyDatabaseName(user))
  const uid = String(user.id)
  const stores: Array<[Storage, boolean]> = [
    [localStorage, false],
    [sessionStorage, true],
  ]
  for (const [store, isSessionStorage] of stores) {
    const keys: string[] = []
    for (let i = 0; i < store.length; i++) {
      const key = store.key(i)
      if (key && shouldPurgeKey(key, uid, isSessionStorage)) keys.push(key)
    }
    for (const key of keys) store.removeItem(key)
  }
  await clearSavedLogin()
}
