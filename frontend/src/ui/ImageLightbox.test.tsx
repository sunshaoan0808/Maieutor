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
    const pointer = (type: string, id: number, x: number, y: number) =>
      act(async () => {
        stage.dispatchEvent(
          new PointerEvent(type, { pointerId: id, clientX: x, clientY: y, bubbles: true } as PointerEventInit),
        )
      })
    await pointer('pointerdown', 1, 10, 10)
    await pointer('pointerdown', 2, 20, 20)
    await pointer('pointermove', 1, 10, 10)
    await pointer('pointermove', 2, 200, 200)
    expect(document.querySelector('img')!.getAttribute('style') || '').not.toContain('width: 100%')
  })
})
