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
