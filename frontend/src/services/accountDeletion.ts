import Dexie from 'dexie'
import { closeStudyDatabase, studyDatabaseName } from '../db/studyDb'
import { clearSavedLogin } from './desktopAuth'

export async function purgeDeletedAccountLocalData(user: { id: number; created_at: string }): Promise<void> {
  closeStudyDatabase()
  await Dexie.delete(studyDatabaseName(user))
  for (const store of [localStorage, sessionStorage]) {
    const keys: string[] = []
    for (let i = 0; i < store.length; i++) {
      const key = store.key(i)
      if (key && key.startsWith('mnemox_')) keys.push(key)
    }
    for (const key of keys) store.removeItem(key)
  }
  await clearSavedLogin()
}
