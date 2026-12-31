import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it } from 'vitest'
import { FocusPieChart } from './FocusPieChart'
import type { FocusPieSlice } from './focusTodoSets'

;(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const roots: Root[] = []

afterEach(() => {
  while (roots.length) roots.pop()?.unmount()
  document.body.innerHTML = ''
})

async function renderChart(props: Parameters<typeof FocusPieChart>[0]) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const root = createRoot(host)
  roots.push(root)
  await act(async () => {
    root.render(<FocusPieChart {...props} />)
  })
  return host
}

describe('FocusPieChart', () => {
  it('folds extra items beyond 8 into an 其他 slice so the ring always totals 100%', async () => {
    const items: FocusPieSlice[] = Array.from({ length: 10 }, (_, idx) => ({
      id: `task-${idx + 1}`,
      label: `任务 ${idx + 1}`,
      minutes: 100 - idx * 8,
      percent: 0,
      count: 2,
      color: '',
    }))
    const total = items.reduce((sum, i) => sum + i.minutes, 0)
    const host = await renderChart({ items, totalMinutes: total, compact: true })

    const legendButtons = [...host.querySelectorAll('ul button')]
    expect(legendButtons).toHaveLength(8)
    expect(legendButtons[7].textContent).toContain('其他（3 项）')

    const pctTotal = legendButtons.reduce((sum, btn) => {
      const m = btn.textContent?.match(/(\d+\.\d+)%/)
      return sum + (m ? Number(m[1]) : 0)
    }, 0)
    expect(pctTotal).toBeCloseTo(100, 0)
  })

  it('closes missing duration gap when totalMinutes exceeds passed slice sum', async () => {
    const items: FocusPieSlice[] = [
      { id: 'a', label: '学习agent第一章', minutes: 112, percent: 22, count: 4, color: '' },
      { id: 'b', label: '学习第二章知识点', minutes: 88, percent: 17.4, count: 3, color: '' },
    ]
    const host = await renderChart({ items, totalMinutes: 508, compact: true })

    // Center compact duration renders cleanly without verbose wrapping text
    expect(host.textContent).toContain('8时28分')
    expect(host.textContent).toContain('累计专注')
    // Remaining 308 min synthesized into 其他 slice so ring never shows an open white hole
    expect(host.textContent).toContain('其他')
    expect(host.querySelectorAll('ul button')).toHaveLength(3)
  })

  it('renders single-item card treatment and toggles locked detail in center readout', async () => {
    const items: FocusPieSlice[] = [
      { id: 'only', label: '学习agent第二章', minutes: 60, percent: 100, count: 2, color: '' },
    ]
    const host = await renderChart({ items, totalMinutes: 60 })

    expect(host.textContent).toContain('1小时')
    expect(host.textContent).toContain('1 项任务')
    expect(host.textContent).toContain('共 2 轮专注')
    const btn = host.querySelector<HTMLButtonElement>('ul button')!
    expect(btn.getAttribute('data-single')).toBe('true')

    await act(async () => { btn.click() })
    expect(btn.getAttribute('aria-pressed')).toBe('true')
    expect(host.textContent).toContain('100.0%')
  })
})
