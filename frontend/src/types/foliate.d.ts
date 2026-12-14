/**
 * foliate-js（MIT，vendored 在 frontend/vendor/foliate-js/）的最小类型声明。
 * 只声明我们实际用到的 API，避免把别人的 JSDoc 全抄一遍。
 */

declare module '*/foliate-js/epubcfi.js' {
  export interface CfiPart {
    index: number
    id?: string
    offset?: number
    temporal?: number
    spatial?: number
    text?: string
    side?: string
  }

  export interface ParsedCfi {
    parent: CfiPart[]
    start: CfiPart | null
    end: CfiPart | null
  }

  export const isCFI: RegExp
  export const parse: (cfi: string) => ParsedCfi
  export const toString: (parsed: ParsedCfi) => string
  export const collapse: (cfi: string, toEnd?: boolean) => string
  export const compare: (a: string, b: string) => number
  export const fromRange: (range: Range, filter?: (node: Node) => boolean) => string
  export const toRange: (doc: Document, parts: ParsedCfi, filter?: (node: Node) => boolean) => Range | null
  export const fromElements: (elements: Element[]) => string
  export const toElement: (doc: Document, parts: ParsedCfi) => Element | null
  export const joinIndir: (...parts: string[]) => string
}

declare module '*/foliate-js/overlayer.js' {
  export class Overlayer {
    constructor(container: Element)
    static highlight: (rects: DOMRect[], options?: Record<string, unknown>) => [x: number, y: number, w: number, h: number][]
  }
}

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
