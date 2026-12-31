import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ImageLightbox } from './ImageLightbox'

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

async function render(props: Parameters<typeof ImageLightbox>[0]) {
  await act(async () => root.render(<ImageLightbox {...props} />))
}

function button(label: string) {
  return Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(
    item => item.textContent?.trim() === label || item.getAttribute('aria-label') === label,
  )
}

describe('ImageLightbox 手机端返回', () => {
  it('渲染「返回阅读」按钮，点了只关灯箱', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', alt: '图 1', onClose })
    expect(button('返回阅读')).toBeTruthy()
    await act(async () => button('返回阅读')!.click())
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('打开时压一条 history，系统返回（popstate）只关灯箱不退出阅读', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', onClose })
    expect(window.history.state?.imageLightbox).toBe(true)
    await act(async () => {
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('用 X 关闭时把 history 里的灯箱层弹掉，避免多退一层', async () => {
    const onClose = vi.fn()
    const back = vi.spyOn(window.history, 'back')
    await render({ open: true, src: '/a.png', onClose })
    await act(async () => button('关闭原图预览')!.click())
    expect(onClose).toHaveBeenCalledTimes(1)
    await act(async () => root.unmount())
    expect(back).toHaveBeenCalled()
    back.mockRestore()
    // 重新挂一个空 root，afterEach 才能正常卸载
    root = createRoot(document.createElement('div'))
  })

  it('底部常驻「关闭」条始终渲染，点了关灯箱', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', alt: '图 1', onClose })
    const labels = Array.from(document.querySelectorAll('button')).map(b => b.textContent?.trim()).filter(Boolean)
    expect(labels).toContain('关闭')
    await act(async () => button('关闭')!.click())
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('默认按宽度铺满（不再被 max-height 压成一条），双指捏合改变缩放', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', alt: '图 1', onClose })
    const img = document.querySelector('img')!
    expect(img.getAttribute('style') || '').toContain('width: 100%')
    const stage = img.parentElement!
    const touch = (type: string, points: Array<{ x: number; y: number }>) => {
      const ev = new Event(type, { bubbles: true, cancelable: true })
      Object.defineProperty(ev, 'touches', { value: points.map(p => ({ clientX: p.x, clientY: p.y })) })
      stage.dispatchEvent(ev)
    }
    await act(async () => {
      touch('touchstart', [{ x: 150, y: 450 }, { x: 240, y: 450 }])
      touch('touchmove', [{ x: 60, y: 450 }, { x: 330, y: 450 }])
    })
    expect(document.querySelector('img')!.getAttribute('style') || '').not.toContain('width: 100%')
  })

  it('没有 target=_blank 的原图链接（手机壳里会黑屏），改成复制链接按钮', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', alt: '图 1', onClose })
    expect(document.querySelector('[role="dialog"] a[target="_blank"]')).toBeNull()
    expect(button('复制链接')).toBeTruthy()
  })

  it('点「复制链接」必给就地可见的反馈（复制成功提示或可长按的链接框）', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', alt: '图 1', onClose })
    await act(async () => button('复制链接')!.click())
    const feedback =
      document.querySelector('input[aria-label="原图链接"]') ||
      Array.from(document.querySelectorAll('span')).find(el => el.textContent === '链接已复制')
    expect(feedback).toBeTruthy()
  })

  it('放大后舞台切到两轴可拖（stageZoomed），重置回 100% 恢复单指滚动', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', alt: '图 1', onClose })
    await act(async () => button('放大')!.click())
    expect(document.querySelector('img')!.parentElement!.className).toMatch(/stageZoomed/)
    await act(async () => button('重置缩放')!.click())
    expect(document.querySelector('img')!.parentElement!.className).not.toMatch(/stageZoomed/)
  })

  it('拖动超过 10px 后补发的那次 click 不关灯箱（否则一拖就消失）', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', alt: '图 1', onClose })
    const stage = document.querySelector('[role="dialog"] img')!.parentElement as HTMLElement
    const fire = (type: string, touches: Array<{ clientX: number; clientY: number }>) => {
      const ev = new Event(type, { bubbles: true })
      Object.defineProperty(ev, 'touches', { value: touches })
      stage.dispatchEvent(ev)
    }
    await act(async () => {
      fire('touchstart', [{ clientX: 100, clientY: 300 }])
      fire('touchmove', [{ clientX: 40, clientY: 300 }])
      fire('touchend', [])
      stage.click()
    })
    expect(onClose).not.toHaveBeenCalled()
  })

  it('放大后单指拖动真的搬动 scrollLeft/Top（不是交给浏览器原生手势）', async () => {
    const onClose = vi.fn()
    await render({ open: true, src: '/a.png', alt: '图 1', onClose })
    const stage = document.querySelector('[role="dialog"] img')!.parentElement as HTMLElement
    Object.defineProperty(stage, 'scrollLeft', { value: 0, writable: true, configurable: true })
    Object.defineProperty(stage, 'scrollTop', { value: 0, writable: true, configurable: true })
    await act(async () => button('放大')!.click())
    const fire = (type: string, touches: Array<{ clientX: number; clientY: number }>) => {
      const ev = new Event(type, { bubbles: true })
      Object.defineProperty(ev, 'touches', { value: touches })
      stage.dispatchEvent(ev)
    }
    await act(async () => {
      fire('touchstart', [{ clientX: 200, clientY: 400 }])
      fire('touchmove', [{ clientX: 150, clientY: 380 }])
      fire('touchend', [])
    })
    expect(stage.scrollLeft).toBe(50)
    expect(stage.scrollTop).toBe(20)
  })
})
