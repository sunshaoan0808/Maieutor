import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Prose } from './Prose'
import { extractMaterialIdFromImageUrl, isSafeFigureSrc, parseFigureExplainSpec } from './FigureExplainBlock'

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('FigureExplainBlock & Prose image viewer', () => {
  it('validates safe figure URLs and extracts material ids', () => {
    expect(isSafeFigureSrc('/api/materials/12/assets/images/arch.png')).toBe(true)
    expect(isSafeFigureSrc('/api/materials/7/file')).toBe(true)
    expect(isSafeFigureSrc('/api/uploads/images/1/a.png')).toBe(true)
    expect(isSafeFigureSrc('https://example.com/fig.png')).toBe(true)
    expect(isSafeFigureSrc('javascript:alert(1)')).toBe(false)
    expect(isSafeFigureSrc('/api/materials/12/assets/../secret.png')).toBe(false)
    expect(extractMaterialIdFromImageUrl('/api/materials/42/assets/arch.png')).toBe(42)
    expect(extractMaterialIdFromImageUrl('/api/materials/9/file')).toBe(9)
    expect(extractMaterialIdFromImageUrl('https://example.com/a.png')).toBeNull()
  })

  it('normalizes 0..100 percentage bboxes and rejects malformed specs cleanly', () => {
    const spec = parseFigureExplainSpec(JSON.stringify({
      src: '/api/materials/12/assets/arch.png',
      title: 'Transformer',
      regions: [{ label: 'Encoder', bbox: [10, 20, 40, 50], explanation: '编码器' }],
    }))
    expect(spec).not.toBeNull()
    expect(spec?.regions[0].bbox).toEqual([0.1, 0.2, 0.4, 0.5])
    expect(parseFigureExplainSpec('{invalid json')).toBeNull()
    expect(parseFigureExplainSpec(JSON.stringify({ src: 'javascript:alert(1)', regions: [] }))).toBeNull()
  })

  it('renders figure-explain block in Prose, switches between overview & split, opens lightbox and source material', () => {
    const onOpenMaterial = vi.fn()
    const payload = JSON.stringify({
      src: '/api/materials/18/assets/images/pipeline.png',
      title: 'RAG 检索链路原图',
      caption: '来自系统设计笔记',
      material_id: 18,
      regions: [
        { label: '查询改写', bbox: [0.05, 0.1, 0.4, 0.35], explanation: '先扩展和归一化用户问题。' },
        { label: '重排与注入', bbox: [0.55, 0.45, 0.4, 0.4], explanation: '按相关性重排后写入上下文。' },
      ],
    })
    const markdown = `下面直接结合原图拆解：\n\n\`\`\`figure-explain\n${payload}\n\`\`\``

    act(() => {
      root.render(<Prose onOpenMaterial={onOpenMaterial}>{markdown}</Prose>)
    })

    expect(host.textContent).toContain('RAG 检索链路原图')
    expect(host.textContent).toContain('查询改写')
    expect(host.textContent).toContain('重排与注入')

    // Overview overlays two region boxes.
    const regionBtns = host.querySelectorAll('button[aria-label^="区域 "]')
    expect(regionBtns).toHaveLength(2)
    expect(regionBtns[0].getAttribute('aria-pressed')).toBe('true')

    act(() => {
      ;(regionBtns[1] as HTMLButtonElement).click()
    })
    expect(regionBtns[1].getAttribute('aria-pressed')).toBe('true')

    // Switch to split view ("拆开精讲") and verify cropped region images render.
    const splitTab = [...host.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(el =>
      el.textContent?.includes('拆开精讲'),
    )!
    act(() => {
      splitTab.click()
    })
    const croppedImgs = host.querySelectorAll('article img')
    expect(croppedImgs).toHaveLength(2)
    expect(croppedImgs[0].getAttribute('src')).toBe('/api/materials/18/assets/images/pipeline.png')

    // Click "原资料" opens material 18.
    const sourceBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(el =>
      el.textContent?.includes('原资料'),
    )!
    act(() => {
      sourceBtn.click()
    })
    expect(onOpenMaterial).toHaveBeenCalledWith(18)

    // Click zoom opens portal lightbox in document.body.
    const zoomBtn = host.querySelector<HTMLButtonElement>('button[aria-label="放大查看原图"]')!
    act(() => {
      zoomBtn.click()
    })
    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog).not.toBeNull()
    expect(dialog?.textContent).toContain('RAG 检索链路原图')

    const closeBtn = dialog?.querySelector<HTMLButtonElement>('button[aria-label="关闭原图预览"]')!
    act(() => {
      closeBtn.click()
    })
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
  })

  it('opens lightbox when clicking a regular Markdown image in Prose', () => {
    act(() => {
      root.render(
        <Prose>{'![注意力权重矩阵示意图](/api/materials/5/assets/attn.png)'}</Prose>,
      )
    })
    const img = host.querySelector<HTMLImageElement>('img')!
    expect(img.getAttribute('src')).toBe('/api/materials/5/assets/attn.png')
    expect(host.textContent).toContain('注意力权重矩阵示意图')

    act(() => {
      img.click()
    })
    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog).not.toBeNull()
    expect(dialog?.querySelector('img')?.getAttribute('src')).toBe('/api/materials/5/assets/attn.png')
  })

  it('rewrites relative SVG links to material asset URL and opens lightbox in place on click', () => {
    act(() => {
      root.render(
        <Prose resolveImageSrc={src => `/api/materials/94/assets/${src}`}>
          {'[原始 SVG 矢量图](images/01/fig1-1.svg)'}
        </Prose>,
      )
    })
    const link = host.querySelector<HTMLAnchorElement>('a')!
    expect(link.getAttribute('href')).toBe('/api/materials/94/assets/images/01/fig1-1.svg')

    const clickEvent = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 })
    act(() => {
      link.dispatchEvent(clickEvent)
    })
    expect(clickEvent.defaultPrevented).toBe(true)

    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog).not.toBeNull()
    expect(dialog?.querySelector('img')?.getAttribute('src')).toBe('/api/materials/94/assets/images/01/fig1-1.svg')
  })
})
