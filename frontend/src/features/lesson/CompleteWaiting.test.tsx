import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CompleteWaiting } from './CompleteWaiting'

let root: Root
let host: HTMLDivElement
let qc: QueryClient

function renderWaiting() {
  return act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <CompleteWaiting />
      </QueryClientProvider>,
    )
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  vi.useFakeTimers()
})

afterEach(async () => {
  await act(async () => root.unmount())
  qc.clear()
  host.remove()
  vi.useRealTimers()
})

describe('CompleteWaiting', () => {
  it('文案随时间从「正在整理这一课的目标与要点」切到「正在批改本课的题目」再到「还在算」，且秒数在走', async () => {
    await renderWaiting()
    // Wait for the initial render to complete
    await act(async () => {
      await Promise.resolve()
    })

    // 初始状态：elapsed = 0，第一阶段
    expect(host.textContent).toContain('正在整理这一课的目标与要点')
    expect(host.textContent).toContain('0s')

    // 推进到 9 秒：应该切到第二阶段
    await act(async () => {
      vi.advanceTimersByTime(9000)
    })

    expect(host.textContent).toContain('正在批改本课的题目，找出你真正卡住的地方')
    expect(host.textContent).toContain('9s')

    // 推进到 30 秒（9 + 20 + 1 = 30 > 25）：应该切到第三阶段
    await act(async () => {
      vi.advanceTimersByTime(20000)
    })

    expect(host.textContent).toContain('还在算，不用重试，算完会自动跳过去')
    expect(host.textContent).toContain('29s')
  })

  it('计时器角色为 status，且有安抚文案', async () => {
    await renderWaiting()
    await act(async () => {
      await Promise.resolve()
    })

    const waitingDiv = host.querySelector('[role="status"][aria-live="polite"]')
    expect(waitingDiv).toBeTruthy()

    expect(host.textContent).toContain('这段时间可以先不动；算完会直接显示本课回顾。')
  })
})