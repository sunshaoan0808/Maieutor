import * as materialApi from '../../services/materialApi'
import type { MaterialItem } from '../../services/materialApi'
import { formatUploadTitle, isIgnoredPath, type CollectedUploadFile } from './folderDrop'
import { checkArchiveUpload, checkUpload, isArchiveFile, isImageFile } from './materialModel'

const DOC_WITH_ASSETS_RE = /\.(md|markdown|html|htm)$/i
const MD_IMG_REF_RE = /!\[[^\]]*\]\(\s*(?:<([^>\r\n]+)>|([^\s)\r\n]+))(?:\s+["'][^"']*["'])?\s*\)/g
const WIKI_IMG_REF_RE = /!\[\[([^\]|\r\n]+)(?:\|[^\]\r\n]*)?\]\]/g
const HTML_IMG_REF_RE = /<img\b[^>]*\bsrc\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))/gi

export interface BatchUploadSummary {
  uploaded: MaterialItem[]
  failed: Array<{ name: string; error: string }>
  skipped: number
}

interface DocImageRefs {
  paths: Set<string>
  basenames: Set<string>
}

function normalizeRefPath(raw: string): string {
  const withoutQuery = raw.trim().split(/[?#]/)[0].replace(/\\/g, '/')
  let decoded = withoutQuery
  try {
    decoded = decodeURIComponent(withoutQuery)
  } catch {
    // Keep raw path when partially encoded.
  }
  const parts: string[] = []
  for (const seg of decoded.split('/')) {
    if (!seg || seg === '.') continue
    if (seg === '..') {
      if (parts.length > 0) parts.pop()
      continue
    }
    parts.push(seg)
  }
  return parts.join('/').toLowerCase()
}

function extractImageRefs(content: string): DocImageRefs {
  const paths = new Set<string>()
  const basenames = new Set<string>()
  if (!content) return { paths, basenames }

  const register = (raw: string | undefined) => {
    if (!raw) return
    const trimmed = raw.trim()
    if (!trimmed || /^(https?:|data:|blob:|\/api\/)/i.test(trimmed)) return
    const norm = normalizeRefPath(trimmed)
    if (!norm) return
    paths.add(norm)
    const slash = norm.lastIndexOf('/')
    basenames.add(slash >= 0 ? norm.slice(slash + 1) : norm)
  }

  for (const m of content.matchAll(MD_IMG_REF_RE)) register(m[1] || m[2])
  for (const m of content.matchAll(WIKI_IMG_REF_RE)) register(m[1])
  for (const m of content.matchAll(HTML_IMG_REF_RE)) register(m[1] || m[2] || m[3])
  return { paths, basenames }
}

function matchesDocRefs(docDir: string, refs: DocImageRefs, imgRel: string, imgName: string): boolean {
  if (refs.paths.size === 0 && refs.basenames.size === 0) return false
  const normImgRel = normalizeRefPath(imgRel)
  const normName = normalizeRefPath(imgName)
  const relFromDoc = docDir && imgRel.startsWith(`${docDir}/`) ? normalizeRefPath(imgRel.slice(docDir.length + 1)) : normImgRel
  if (refs.paths.has(relFromDoc) || refs.paths.has(normImgRel)) return true
  for (const refPath of refs.paths) {
    if (normImgRel.endsWith(`/${refPath}`) || relFromDoc.endsWith(`/${refPath}`)) return true
  }
  return refs.basenames.has(normName)
}

/**
 * Shared batch uploader for ProjectWorkspace / ProjectDialog so dragging a folder,
 * ZIP archive, or Markdown + companion images behaves consistently with MaterialsPage.
 */
export async function uploadCollectedToLibrary(
  input: Array<File | CollectedUploadFile>,
  errorMessage: (error: unknown) => string,
): Promise<BatchUploadSummary> {
  const rawEntries: CollectedUploadFile[] = input
    .map(item =>
      'file' in item
        ? item
        : { file: item, relativePath: (item as File & { webkitRelativePath?: string }).webkitRelativePath || item.name },
    )
    .filter(entry => entry.file && entry.file.size > 0 && !isIgnoredPath(entry.relativePath || entry.file.name))

  const uploaded: MaterialItem[] = []
  const failed: Array<{ name: string; error: string }> = []
  let skipped = 0

  const hasDocWithAssets = rawEntries.some(e => DOC_WITH_ASSETS_RE.test(e.file.name))
  const docsAndFiles: CollectedUploadFile[] = []
  const archives: CollectedUploadFile[] = []
  const companionImages: CollectedUploadFile[] = []

  for (const entry of rawEntries) {
    if (isArchiveFile(entry.file)) {
      if (checkArchiveUpload(entry.file).ok) archives.push(entry)
      else skipped += 1
      continue
    }
    if (isImageFile(entry.file)) {
      if (!checkUpload(entry.file).ok) {
        skipped += 1
        continue
      }
      if (hasDocWithAssets) companionImages.push(entry)
      else docsAndFiles.push(entry)
      continue
    }
    if (checkUpload(entry.file).ok) docsAndFiles.push(entry)
    else skipped += 1
  }

  for (const arch of archives) {
    try {
      const res = await materialApi.uploadMaterialArchive(arch.file, { syncToRag: true })
      uploaded.push(...res.uploaded)
      skipped += res.skipped.length
      for (const f of res.failed) failed.push({ name: f.filename, error: f.reason })
    } catch (error) {
      failed.push({ name: arch.file.name, error: errorMessage(error) })
    }
  }

  const landedDocs: Array<{ id: number; dir: string; refs: DocImageRefs }> = []
  for (const entry of docsAndFiles) {
    const title = formatUploadTitle(entry.file, entry.relativePath)
    const syncToRag = isImageFile(entry.file) ? false : true
    try {
      const res = await materialApi.uploadMaterial(entry.file, { title, syncToRag })
      uploaded.push(res)
      if (DOC_WITH_ASSETS_RE.test(entry.file.name)) {
        const rel = (entry.relativePath || entry.file.name).replace(/\\/g, '/')
        const slash = rel.lastIndexOf('/')
        landedDocs.push({
          id: res.id,
          dir: slash >= 0 ? rel.slice(0, slash) : '',
          refs: extractImageRefs(res.content ?? ''),
        })
      }
    } catch (error) {
      failed.push({ name: title, error: errorMessage(error) })
    }
  }

  for (const img of companionImages) {
    const imgRel = (img.relativePath || img.file.name).replace(/\\/g, '/').replace(/^\/+/, '')
    const referenced = landedDocs.filter(doc => matchesDocRefs(doc.dir, doc.refs, imgRel, img.file.name))
    if (referenced.length > 0) {
      for (const doc of referenced) {
        const relFromDoc = doc.dir && imgRel.startsWith(`${doc.dir}/`) ? imgRel.slice(doc.dir.length + 1) : imgRel
        try {
          await materialApi.uploadMaterialAsset(doc.id, img.file, relFromDoc)
        } catch (error) {
          failed.push({ name: `配图：${relFromDoc}`, error: errorMessage(error) })
        }
      }
      continue
    }
    const title = formatUploadTitle(img.file, img.relativePath)
    try {
      const res = await materialApi.uploadMaterial(img.file, { title, syncToRag: false })
      uploaded.push(res)
    } catch (error) {
      failed.push({ name: title, error: errorMessage(error) })
    }
  }

  return { uploaded, failed, skipped }
}
