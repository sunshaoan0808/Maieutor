export interface CollectedUploadFile {
  file: File
  relativePath: string
}

interface EntryLike {
  isFile: boolean
  isDirectory: boolean
  name: string
  fullPath?: string
  file?: (cb: (file: File) => void, err?: (e: unknown) => void) => void
  createReader?: () => { readEntries: (cb: (entries: EntryLike[]) => void, err?: (e: unknown) => void) => void }
}

const MAX_DROPPED_FILES = 100

export function isIgnoredPath(pathOrName: string): boolean {
  const parts = pathOrName.replace(/\\/g, '/').split('/').filter(Boolean)
  if (parts.length === 0) return true
  return parts.some(p => p === '__MACOSX' || p === '.DS_Store' || p.startsWith('._') || p.startsWith('.'))
}

export function formatUploadTitle(file: File, relativePath?: string): string {
  const rel = (relativePath || (file as File & { webkitRelativePath?: string }).webkitRelativePath || '').replace(/\\/g, '/').trim()
  if (!rel || !rel.includes('/')) return file.name
  const parts = rel.split('/').filter(Boolean)
  if (parts.length <= 1) return file.name
  return parts.slice(-2).join(' / ').slice(0, 200)
}

function readAllDirectoryEntries(reader: NonNullable<EntryLike['createReader']> extends () => infer R ? R : never): Promise<EntryLike[]> {
  return new Promise(resolve => {
    const out: EntryLike[] = []
    const step = () => {
      reader.readEntries(
        batch => {
          if (!batch || batch.length === 0) {
            resolve(out)
          } else {
            out.push(...batch)
            step()
          }
        },
        () => resolve(out),
      )
    }
    step()
  })
}

async function traverseEntry(entry: EntryLike, prefix: string, out: CollectedUploadFile[]): Promise<void> {
  if (out.length >= MAX_DROPPED_FILES) return
  const rel = prefix ? `${prefix}/${entry.name}` : entry.name
  if (isIgnoredPath(rel)) return

  if (entry.isFile && entry.file) {
    const file = await new Promise<File | null>(resolve => {
      entry.file!(f => resolve(f), () => resolve(null))
    })
    if (file) out.push({ file, relativePath: rel })
    return
  }

  if (entry.isDirectory && entry.createReader) {
    const children = await readAllDirectoryEntries(entry.createReader())
    for (const child of children) {
      if (out.length >= MAX_DROPPED_FILES) break
      await traverseEntry(child, rel, out)
    }
  }
}

export async function extractDroppedFiles(dataTransfer: DataTransfer): Promise<CollectedUploadFile[]> {
  const items = Array.from(dataTransfer.items ?? [])
  const entries: EntryLike[] = []
  for (const item of items) {
    const getter = (item as DataTransferItem & { webkitGetAsEntry?: () => EntryLike | null }).webkitGetAsEntry
    if (typeof getter === 'function') {
      const entry = getter.call(item)
      if (entry) entries.push(entry)
    }
  }

  if (entries.length > 0) {
    const collected: CollectedUploadFile[] = []
    for (const entry of entries) {
      if (collected.length >= MAX_DROPPED_FILES) break
      await traverseEntry(entry, '', collected)
    }
    return collected
  }

  return Array.from(dataTransfer.files ?? [])
    .filter(f => !isIgnoredPath(f.name))
    .slice(0, MAX_DROPPED_FILES)
    .map(file => ({
      file,
      relativePath: (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name,
    }))
}
