/**
 * foliate-js（MIT，vendored 在 frontend/vendor/foliate-js/）的最小类型声明。
 * 只声明我们实际用到的 API，避免把别人的 JSDoc 全抄一遍。
 */

declare module '*/foliate-js/epub.js' {
  export interface EpubSection {
    id: string
    load: () => Promise<unknown>
    unload: () => void
    createDocument: () => Promise<Document>
    size?: { size: number }
    cfi?: string
    linear?: boolean
    resolveHref: (href: string) => string
  }

  export interface EpubTocItem {
    label: string
    href: string
    subitems?: EpubTocItem[]
  }

  export interface EpubSource {
    loadText: (uri: string) => Promise<string | null>
    loadBlob: (uri: string) => Blob
    getSize: (uri: string) => { size: number } | undefined
    sha1: (blob: Blob) => Promise<string>
  }

  export class EPUB {
    constructor(source: EpubSource)
    init: () => Promise<void>
    open: () => Promise<this>
    sections: EpubSection[]
    toc?: EpubTocItem[]
    metadata?: Record<string, unknown>
    getCover?: () => Promise<Blob | null>
  }
}
