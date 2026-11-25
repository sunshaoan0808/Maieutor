import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import { MasteryDelta } from './MasteryDelta'

it('hides absent, unverified and model-less chapter changes', () => {
  for (const props of [
    { before: null, after: null, modelVersion: 'v1' },
    { before: 10, after: 90, modelVersion: null },
    { before: 10, after: 90, modelVersion: 'v1', reason: 'uncalibrated' },
    { before: 10, after: 90, modelVersion: 'v1' },
  ]) {
    const html = renderToStaticMarkup(<MasteryDelta label="Chapter" {...props} fallback="More practice needed" />)
    expect(html).toContain('More practice needed')
    expect(html).not.toContain('90%')
  }
})
it('shows a verified change, its direction, coverage and confidence accessibly', () => {
  const html = renderToStaticMarkup(<MasteryDelta label="Chapter" before={62} after={48} modelVersion="v1"
    coverage={0.75} confidence={0.8} observedConcepts={3} totalConcepts={4} source="Quiz" />)
  expect(html).toContain('62% → 48%')
  expect(html).toContain('下降')
  expect(html).toContain('3/4')
  expect(html).toContain('80%')
  expect(html).toContain('role="status"')
})
it('keeps a concept-only change separate from chapter coverage', () => {
  const html = renderToStaticMarkup(<MasteryDelta label="Concept" scope="concept" before={40} after={40}
    modelVersion="concept-v1" confidence={0.6} source="Self-rated practice" />)
  expect(html).toContain('40% → 40%')
  expect(html).toContain('持平')
  expect(html).toContain('Self-rated practice')
  expect(html).not.toContain('知识点')
})
