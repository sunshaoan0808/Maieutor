import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { RootRedirect } from './App'

function CoachLocation() {
  const loc = useLocation()
  return <div data-testid="coach-location">{loc.pathname + loc.search}</div>
}

function renderAt(entry: string) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const root = createRoot(host)
  act(() => {
    root.render(
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/" element={<RootRedirect />} />
          <Route path="/today" element={<div data-testid="today-page">today</div>} />
          <Route path="/coach" element={<CoachLocation />} />
        </Routes>
      </MemoryRouter>,
    )
  })
  return {
    host,
    unmount: () => {
      act(() => root.unmount())
      host.remove()
    },
  }
}

describe('RootRedirect', () => {
  it('keeps legacy coach query links on the coach route', () => {
    const view = renderAt('/?material_id=22&reader=1')
    expect(view.host.textContent).toBe('/coach?material_id=22&reader=1')
    view.unmount()
  })

  it('sends a bare root to today', () => {
    const view = renderAt('/')
    expect(view.host.textContent).toBe('today')
    view.unmount()
  })
})
