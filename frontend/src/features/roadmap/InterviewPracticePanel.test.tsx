// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { InterviewPracticePanel } from './InterviewPracticePanel'

let host: HTMLDivElement
let root: Root

function RouteProbe() {
  const location = useLocation()
  return <div data-testid="route">{location.pathname + location.search}</div>
}

beforeEach(async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={['/roadmap']}>
        <InterviewPracticePanel nodeKey="v2_R04" nodeTitle="R04 · Hybrid/RRF/Rerank" />
        <RouteProbe />
      </MemoryRouter>,
    )
  })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

it('displays a grounded interview prompt while keeping route mastery unchanged', () => {
  expect(host.textContent).toContain('这节知识在面试中怎么问')
  expect(host.textContent).toContain('RRF')
  expect(host.textContent).toContain('口头模拟不自动视为工程实操通过')
  const reference = host.querySelector('a[href="https://linux.do/t/topic/3076933"]')
  expect(reference?.getAttribute('target')).toBe('_blank')
})

it('hands off a prefilled but not yet submitted prompt to coach', async () => {
  const button = Array.from(host.querySelectorAll('button')).find(el => el.textContent?.includes('去教练模拟回答'))
  expect(button).toBeTruthy()
  await act(async () => button!.dispatchEvent(new MouseEvent('click', { bubbles: true })))
  const route = host.querySelector('[data-testid="route"]')?.textContent || ''
  expect(route.startsWith('/coach?draft=')).toBe(true)
  expect(decodeURIComponent(route)).toContain('先只提出第一题')
  expect(decodeURIComponent(route)).toContain('R04')
})
