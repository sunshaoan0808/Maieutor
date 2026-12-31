import { beforeEach, expect, it, vi } from 'vitest'

vi.mock('dexie', () => ({ default: { delete: vi.fn().mockResolvedValue(undefined) } }))
vi.mock('../db/studyDb', () => ({
  closeStudyDatabase: vi.fn(),
  studyDatabaseName: vi.fn(() => 'StudyAssistantDB:user:42:creation'),
}))
vi.mock('./desktopAuth', () => ({ clearSavedLogin: vi.fn().mockResolvedValue(true) }))

import Dexie from 'dexie'
import { closeStudyDatabase, studyDatabaseName } from '../db/studyDb'
import { clearSavedLogin } from './desktopAuth'
import { purgeDeletedAccountLocalData } from './accountDeletion'

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  vi.clearAllMocks()
})

it('closes the current offline DB and deletes only the scoped account database', async () => {
  localStorage.setItem('mnemox_note_draft:42', 'private note')
  localStorage.setItem('theme-personal', 'not the learning data cache')
  sessionStorage.setItem('mnemox_test', 'private')
  await purgeDeletedAccountLocalData({ id: 42, created_at: '2026-10-12T00:00:00Z' })
  expect(closeStudyDatabase).toHaveBeenCalledTimes(1)
  expect(studyDatabaseName).toHaveBeenCalledWith({ id: 42, created_at: '2026-10-12T00:00:00Z' })
  expect(Dexie.delete).toHaveBeenCalledWith('StudyAssistantDB:user:42:creation')
  expect(localStorage.getItem('mnemox_note_draft:42')).toBeNull()
  expect(sessionStorage.getItem('mnemox_test')).toBeNull()
  expect(localStorage.getItem('theme-personal')).toBe('not the learning data cache')
  expect(clearSavedLogin).toHaveBeenCalledOnce()
})

it('purges all account-scoped and global session keys for the deleted user without touching other users', async () => {
  // Deleted user (42) keys
  localStorage.setItem('pomodoro-storage:user:42:2026-10-12T00%3A00%3A00Z', 'pomo-42')
  localStorage.setItem('pomodoro-storage:user:42', 'pomo-42-legacy')
  localStorage.setItem('mx_orb_said:42', '["tip1"]')
  localStorage.setItem('mx_composer_draft:u42:main:new:p7:edits', '["编辑内容"]')
  localStorage.setItem('mx_composer_draft:u420:main:new', 'other')
  localStorage.setItem('mx_orb_appearance:42', '{"mood":"calm"}')
  localStorage.setItem('mnemox.review-attempt:42:StudyAssistantDB:card:1', 'attempt-42')
  localStorage.setItem('mnemox_pomodoro_focus_tasks:user:42', 'tasks-42')
  localStorage.setItem('mnemox_pomodoro_task_sets:user:42', 'sets-42')
  localStorage.setItem('mnemox_onboarding_dismissed_42', 'true')
  localStorage.setItem('mx_sidebar_expanded_projects', '[1,2]')
  localStorage.setItem('chat_activeProjectId', '9')
  localStorage.setItem('chat_activeConversationId', '11')
  sessionStorage.setItem('mnemox.question-answers:42:src1', '{"0":"A"}')

  // Other users' keys (including numeric prefix collision 420 and distinct user 99)
  localStorage.setItem('pomodoro-storage:user:99:2026-10-12T00%3A00%3A00Z', 'pomo-99')
  localStorage.setItem('pomodoro-storage:user:420:2026-10-12T00%3A00%3A00Z', 'pomo-420')
  localStorage.setItem('mx_orb_said:99', '["tip99"]')
  localStorage.setItem('mx_orb_said:420', '["tip420"]')
  localStorage.setItem('mx_orb_appearance:99', '{"mood":"focus"}')
  localStorage.setItem('mnemox.review-attempt:99:StudyAssistantDB:card:1', 'attempt-99')
  localStorage.setItem('mnemox_pomodoro_focus_tasks:user:99', 'tasks-99')
  localStorage.setItem('mnemox_pomodoro_focus_tasks:user:420', 'tasks-420')
  localStorage.setItem('mnemox_onboarding_dismissed_99', 'true')
  localStorage.setItem('mnemox_focus_instrument', 'hourglass')
  sessionStorage.setItem('mnemox.question-answers:99:src1', '{"0":"B"}')

  await purgeDeletedAccountLocalData({ id: 42, created_at: '2026-10-12T00:00:00Z' })

  // All deleted user's keys & global session keys removed
  expect(localStorage.getItem('pomodoro-storage:user:42:2026-10-12T00%3A00%3A00Z')).toBeNull()
  expect(localStorage.getItem('pomodoro-storage:user:42')).toBeNull()
  expect(localStorage.getItem('mx_orb_said:42')).toBeNull()
  expect(localStorage.getItem('mx_composer_draft:u42:main:new:p7:edits')).toBeNull()
  expect(localStorage.getItem('mx_composer_draft:u420:main:new')).toBe('other')
  expect(localStorage.getItem('mx_orb_appearance:42')).toBeNull()
  expect(localStorage.getItem('mnemox.review-attempt:42:StudyAssistantDB:card:1')).toBeNull()
  expect(localStorage.getItem('mnemox_pomodoro_focus_tasks:user:42')).toBeNull()
  expect(localStorage.getItem('mnemox_pomodoro_task_sets:user:42')).toBeNull()
  expect(localStorage.getItem('mnemox_onboarding_dismissed_42')).toBeNull()
  expect(localStorage.getItem('mx_sidebar_expanded_projects')).toBeNull()
  expect(localStorage.getItem('chat_activeProjectId')).toBeNull()
  expect(localStorage.getItem('chat_activeConversationId')).toBeNull()
  expect(sessionStorage.getItem('mnemox.question-answers:42:src1')).toBeNull()

  // All other users' keys & browser-level preferences preserved
  expect(localStorage.getItem('pomodoro-storage:user:99:2026-10-12T00%3A00%3A00Z')).toBe('pomo-99')
  expect(localStorage.getItem('pomodoro-storage:user:420:2026-10-12T00%3A00%3A00Z')).toBe('pomo-420')
  expect(localStorage.getItem('mx_orb_said:99')).toBe('["tip99"]')
  expect(localStorage.getItem('mx_orb_said:420')).toBe('["tip420"]')
  expect(localStorage.getItem('mx_orb_appearance:99')).toBe('{"mood":"focus"}')
  expect(localStorage.getItem('mnemox.review-attempt:99:StudyAssistantDB:card:1')).toBe('attempt-99')
  expect(localStorage.getItem('mnemox_pomodoro_focus_tasks:user:99')).toBe('tasks-99')
  expect(localStorage.getItem('mnemox_pomodoro_focus_tasks:user:420')).toBe('tasks-420')
  expect(localStorage.getItem('mnemox_onboarding_dismissed_99')).toBe('true')
  expect(localStorage.getItem('mnemox_focus_instrument')).toBe('hourglass')
  expect(sessionStorage.getItem('mnemox.question-answers:99:src1')).toBe('{"0":"B"}')
})
