import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { GeneratingStages, stageFor } from './GeneratingStages'

let container: HTMLDivElement
let root: Root

beforeEach(() => {
  vi.useFakeTimers()
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
  vi.useRealTimers()
})

function text() {
  return container.textContent ?? ''
}

describe('GeneratingStages', () => {
  it('阶段文案按真实耗时切换，秒表跟着走', () => {
    act(() => root.render(<GeneratingStages />))
    expect(text()).toContain('正在读这一章的原文')
    expect(text()).toContain('0s')

    act(() => vi.advanceTimersByTime(3500))
    expect(text()).toContain('在把要点理成顺序')
    expect(text()).toContain('3s')

    act(() => vi.advanceTimersByTime(5000))
    expect(text()).toContain('还在写，再等一会儿')
    expect(text()).toContain('8s')
  })

  it('安抚句始终在，容器是 polite 状态区', () => {
    act(() => root.render(<GeneratingStages />))
    expect(text()).toContain('这一步要十几秒，不用刷新')
    const status = container.querySelector('[role="status"]')
    expect(status?.getAttribute('aria-live')).toBe('polite')
  })

  it('卸载后清掉计时器，不再更新', () => {
    const clearSpy = vi.spyOn(window, 'clearInterval')
    act(() => root.render(<GeneratingStages />))
    act(() => root.unmount())
    expect(clearSpy).toHaveBeenCalled()
    expect(() => vi.advanceTimersByTime(5000)).not.toThrow()
    // 重新挂载以让 afterEach 的 unmount 有对象
    root = createRoot(container)
  })

  it('stageFor 的边界是左闭右开', () => {
    expect(stageFor(0)).toBe('正在读这一章的原文')
    expect(stageFor(2.9)).toBe('正在读这一章的原文')
    expect(stageFor(3)).toBe('在把要点理成顺序')
    expect(stageFor(7.9)).toBe('在把要点理成顺序')
    expect(stageFor(8)).toBe('还在写，再等一会儿')
  })
})
