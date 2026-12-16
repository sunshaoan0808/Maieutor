import { normalizeFolderPath } from '../materials/folderDrop'

export const OPEN_SPLIT_NOTE_EVENT = 'mx:open-split-note'

export function openNoteInSplitPanel(noteId: string): void {
  if (typeof window === 'undefined' || !noteId) return
  window.dispatchEvent(new CustomEvent<{ noteId: string }>(OPEN_SPLIT_NOTE_EVENT, { detail: { noteId } }))
}

export function noteCustomFolderStorageKey(userId: number | string | null | undefined): string {
  return `maieutor:note-custom-folders:${userId ?? 'guest'}`
}

export function readCustomNoteFolders(userId: number | string | null | undefined): string[] {
  try {
    const raw = window.localStorage.getItem(noteCustomFolderStorageKey(userId))
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed)
      ? parsed.map(x => normalizeFolderPath(String(x))).filter(Boolean)
      : []
  } catch {
    return []
  }
}
