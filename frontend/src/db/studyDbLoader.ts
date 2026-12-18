type StudyDbModule = typeof import('./studyDb')

let generation = 0
let loaded: StudyDbModule | null = null
let modulePromise: Promise<StudyDbModule> | null = null

function loadStudyDb(): Promise<StudyDbModule> {
  if (!modulePromise) modulePromise = import('./studyDb')
  return modulePromise
}

/** Opens the per-account Dexie database after loading the large DB chunk on demand. */
export async function openStudyDatabaseLazy(user: { id: number; created_at: string }): Promise<void> {
  const requestGeneration = generation
  const mod = await loadStudyDb()
  if (requestGeneration !== generation) {
    throw new DOMException('登录会话已变化', 'AbortError')
  }
  loaded = mod
  await mod.openStudyDatabase(user)
}

/** Closes the active DB if loaded; a pending open from an older session is invalidated. */
export function closeStudyDatabaseLazy(): void {
  generation += 1
  loaded?.closeStudyDatabase()
}
