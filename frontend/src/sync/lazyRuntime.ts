import { syncEngine } from './SyncEngine'
import { notesSyncAdapter } from './adapters/notesSyncAdapter'
import { goalsSyncAdapter } from './adapters/goalsSyncAdapter'
import { goalTasksSyncAdapter } from './adapters/goalTasksSyncAdapter'
import { ankiCardsSyncAdapter } from './adapters/ankiCardsSyncAdapter'

let runtimePromise: Promise<void> | null = null

export function startSyncRuntime(): Promise<void> {
  if (!runtimePromise) {
    runtimePromise = Promise.resolve().then(() => {
      syncEngine.registerAdapter(notesSyncAdapter)
      syncEngine.registerAdapter(goalsSyncAdapter)
      syncEngine.registerAdapter(goalTasksSyncAdapter)
      syncEngine.registerAdapter(ankiCardsSyncAdapter)
      // wrongQuestionsSyncAdapter is intentionally omitted: WrongQuestionsPage queries the API via React Query and nothing reads db.wrongQuestions.
      syncEngine.start(true)
    })
  }
  return runtimePromise
}
