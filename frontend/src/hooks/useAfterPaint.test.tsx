import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { useAfterPaint } from './useAfterPaint'

function Probe({ ready, delayMs }: { ready: boolean; delayMs: number }) {
  const done = useAfterPaint(ready, delayMs)
  return <span data-done={String(done)} />
}

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

async function flush(ms: number) {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, ms))
  })
}

it('stays false until the critical view is ready, then waits for paint and delay', async () => {
  await act(async () => {
    root.render(<Probe ready={false} delayMs={40} />)
  })
  await flush(80)
  expect(host.querySelector('span')?.getAttribute('data-done')).toBe('false')

  await act(async () => {
    root.render(<Probe ready={true} delayMs={40} />)
  })
  await flush(20)
  expect(host.querySelector('span')?.getAttribute('data-done')).toBe('false')

  await flush(180)
  expect(host.querySelector('span')?.getAttribute('data-done')).toBe('true')
})
