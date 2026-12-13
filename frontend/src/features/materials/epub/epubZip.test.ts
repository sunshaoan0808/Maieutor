import { describe, expect, it } from 'vitest'
import { strToU8, zipSync } from 'fflate'
import {
  createEpubSource,
  decodeEpubEntries,
  flattenToc,
  openEpub,
  sha1OfBlob,
} from './epubZip'

const CONTAINER = `<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>`

const OPF = `<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>测试书</dc:title>
    <dc:identifier id="uid">urn:uuid:test</dc:identifier>
    <dc:language>zh-CN</dc:language>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>`

const NAV = `<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
  <head><title>目录</title></head>
  <body>
    <nav epub:type="toc">
      <ol>
        <li><a href="ch1.xhtml">第一章</a>
          <ol><li><a href="ch2.xhtml">第一节</a></li></ol>
        </li>
      </ol>
    </nav>
  </body>
</html>`

const chapter = (label: string) => `<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>${label}</title></head><body><h1>${label}</h1><p>正文内容</p></body></html>`

function makeEpub(extra: Record<string, Uint8Array> = {}): Uint8Array {
  return zipSync({
    'mimetype': strToU8('application/epub+zip'),
    'META-INF/container.xml': strToU8(CONTAINER),
    'OEBPS/content.opf': strToU8(OPF),
    'OEBPS/nav.xhtml': strToU8(NAV),
    'OEBPS/ch1.xhtml': strToU8(chapter('第一章')),
    'OEBPS/ch2.xhtml': strToU8(chapter('第二章')),
    ...extra,
  })
}

function asArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer
}

describe('decodeEpubEntries', () => {
  it('把 zip 展开成路径 → 字节', () => {
    const entries = decodeEpubEntries(asArrayBuffer(makeEpub()))
    expect(Object.keys(entries)).toContain('META-INF/container.xml')
    expect(Object.keys(entries)).toContain('OEBPS/ch1.xhtml')
  })
})

describe('createEpubSource', () => {
  const entries = decodeEpubEntries(asArrayBuffer(makeEpub()))

  it('loadText 读文本，缺失返回 null', async () => {
    const source = createEpubSource(entries)
    expect(await source.loadText('META-INF/container.xml')).toContain('rootfile')
    expect(await source.loadText('META-INF/missing.xml')).toBeNull()
  })

  it('loadBlob 缺失时抛错而不是静默返回空', () => {
    const source = createEpubSource(entries)
    expect(() => source.loadBlob('OEBPS/nope.png')).toThrow(/缺少资源/)
    expect(source.loadBlob('OEBPS/ch1.xhtml').size).toBeGreaterThan(0)
  })

  it('getSize 暴露字节数，缺失返回 undefined', () => {
    const source = createEpubSource(entries)
    expect(source.getSize('OEBPS/ch1.xhtml')?.size).toBeGreaterThan(0)
    expect(source.getSize('OEBPS/nope.png')).toBeUndefined()
  })

  it('容忍 URL 转义过的路径', async () => {
    const zipped = decodeEpubEntries(
      asArrayBuffer(
        zipSync({
          'META-INF/container.xml': strToU8(CONTAINER),
          'OEBPS/我的 图.png': strToU8('x'),
        }),
      ),
    )
    const source = createEpubSource(zipped)
    expect(source.getSize('OEBPS/%E6%88%91%E7%9A%84%20%E5%9B%BE.png')?.size).toBe(1)
  })
})

describe('openEpub', () => {
  it('解析章节与目录', async () => {
    const book = await openEpub(asArrayBuffer(makeEpub()))
    expect(book.sections).toHaveLength(2)
    expect(book.sections[0].id).toContain('ch1.xhtml')
    expect(book.toc?.[0]?.label).toBe('第一章')
  })

  it('章节能渲染成 document', async () => {
    const book = await openEpub(asArrayBuffer(makeEpub()))
    const doc = await book.sections[0].createDocument()
    expect(doc.body.textContent).toContain('正文内容')
  })
})

describe('flattenToc', () => {
  it('嵌套目录按深度平铺', () => {
    const flat = flattenToc([
      { label: '第一章', href: 'ch1.xhtml', subitems: [{ label: '第一节', href: 'ch1-1.xhtml' }] },
      { label: '第二章', href: 'ch2.xhtml' },
    ])
    expect(flat).toEqual([
      { label: '第一章', href: 'ch1.xhtml', depth: 0 },
      { label: '第一节', href: 'ch1-1.xhtml', depth: 1 },
      { label: '第二章', href: 'ch2.xhtml', depth: 0 },
    ])
  })

  it('空目录返回空数组', () => {
    expect(flattenToc(undefined)).toEqual([])
  })
})

describe('sha1OfBlob', () => {
  it('返回 40 位十六进制（字体混淆解密用）', async () => {
    const hex = await sha1OfBlob(new Blob([new Uint8Array([1, 2, 3])]))
    expect(hex).toMatch(/^[0-9a-f]{40}$/)
  })
})
