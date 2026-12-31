/**
 * EPUB 容器解包层。
 *
 * foliate-js 的 `EPUB` 构造器不认识 zip，只接受 `loadText/loadBlob/getSize/sha1`
 * 四个回调（见 vendor/foliate-js/epub.js 的 `constructor`）。所以解压在我们这侧做：
 * fflate 的 unzipSync 一次性把整个 EPUB 展开成 `路径 → 字节` 的字典，
 * 再包成一个惰性回调集合交给 foliate。
 *
 * 这么切的好处：
 * - 不用引 foliate 的 `view.js`（它带 `./vendor/zip.js`、`vendor/pdfjs/*` 一堆动态 import）；
 * - 单测不需要 DOM/网络，直接喂内存里的 zip；
 * - 同一份 entries 可以复用于封面、TOC、图片资源。
 */
import { unzipSync } from 'fflate'
import type { EPUB, EpubSource } from '../../../../vendor/foliate-js/epub.js'

export type EpubEntries = Record<string, Uint8Array>

/** 单本上限，防止误传一个 GB 级的压缩包把标签页干崩。 */
export const MAX_EPUB_BYTES = 200 * 1024 * 1024

export function decodeEpubEntries(buffer: ArrayBuffer): EpubEntries {
  if (buffer.byteLength > MAX_EPUB_BYTES) {
    throw new Error(`EPUB 体积 ${(buffer.byteLength / 1048576).toFixed(1)}MB 超过上限 ${MAX_EPUB_BYTES / 1048576}MB`)
  }
  return unzipSync(new Uint8Array(buffer)) as EpubEntries
}

/** 去掉前导 `/` 与 `./`，并容忍百分号转义。 */
function normalizeHref(href: string): string[] {
  const clean = href.replace(/\\/g, '/').replace(/^\.\//, '').replace(/^\/+/, '')
  const candidates = [clean]
  try {
    const decoded = decodeURIComponent(clean)
    if (decoded !== clean) candidates.push(decoded)
  } catch {
    /* 非法转义串，忽略 */
  }
  return candidates
}

function lookup(entries: EpubEntries, href: string): Uint8Array | undefined {
  for (const key of normalizeHref(href)) {
    const hit = entries[key]
    if (hit) return hit
  }
  // 少数打包工具有大小写/目录前缀不一致的毛病，做一次小写兜底
  const lowered = normalizeHref(href).map((k) => k.toLowerCase())
  const found = Object.keys(entries).find((k) => lowered.includes(k.toLowerCase()))
  return found ? entries[found] : undefined
}

export async function sha1OfBlob(blob: Blob): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-1', await blob.arrayBuffer())
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('')
}

/** 把 entries 包成 foliate 需要的回调集合。 */
export function createEpubSource(entries: EpubEntries): EpubSource {
  const decoder = new TextDecoder('utf-8')
  return {
    loadText: async (uri: string) => {
      const bytes = lookup(entries, uri)
      return bytes ? decoder.decode(bytes) : null
    },
    loadBlob: (uri: string) => {
      const bytes = lookup(entries, uri)
      if (!bytes) throw new Error(`EPUB 缺少资源: ${uri}`)
      return new Blob([bytes.slice()])
    },
    getSize: (uri: string) => {
      const bytes = lookup(entries, uri)
      return bytes ? { size: bytes.byteLength } : undefined
    },
    sha1: sha1OfBlob,
  }
}

/** 从 zip 字节直接开一本书（不负责 DOM 渲染）。 */
export async function openEpub(buffer: ArrayBuffer): Promise<EPUB> {
  const entries = decodeEpubEntries(buffer)
  const book = new (await import('../../../../vendor/foliate-js/epub.js')).EPUB(createEpubSource(entries))
  await book.init()
  return book
}

/** 平铺 TOC（foliate 的 toc 可能是嵌套 subitems）。 */
export function flattenToc(items: Array<{ label: string; href: string; subitems?: unknown[] }> | undefined, depth = 0): Array<{ label: string; href: string; depth: number }> {
  if (!items?.length) return []
  return items.flatMap((item) => [
    { label: item.label, href: item.href, depth },
    ...flattenToc(item.subitems as never, depth + 1),
  ])
}
