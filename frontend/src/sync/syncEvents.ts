/** Local write intent committed; immediate, generation-checked sync may begin. */
export const LOCAL_SYNC_NEEDED = 'mnemox:sync-needed'

export function signalLocalSyncNeeded(): void {
  window.dispatchEvent(new Event(LOCAL_SYNC_NEEDED))
}
