import { renderToStaticMarkup } from 'react-dom/server'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChapterProgressSnapshot, ConceptFact } from '../services/learningApi'
import { TooltipProvider } from './controls'
import { ConceptDotsMini, ConceptProgress } from './ConceptProgress'
import { diffProgress, glowSinceLastVisit, joinNames, staggerFor } from './conceptProgressModel'

const concept = (id: number, ways: ConceptFact['ways'], attention: ConceptFact['attention'] = null, at: string | null = null): ConceptFact =>
  ({ id, name: `C${id}`, ways, attention, last_evidence_at: at ?? (ways.length ? '2026-10-15T08:00:00Z' : null) })
const snap = (concepts: ConceptFact[], reason = 'evidence_insufficient'): ChapterProgressSnapshot => ({
  chapter_id: 7, total_concepts: concepts.length, reason, concepts,
  observed_concepts: concepts.filter(c => c.ways.length).length,
  source_counts: { explanation: 0, quiz: 0, review: 0, application: 0 },
})

describe('diffProgress', () => {
  it('classifies lit, deepened, dimmed, unlit and unchanged dots', () => {
    const before = snap([concept(1, []), concept(2, ['quiz']), concept(3, ['quiz', 'review']), concept(4, ['quiz']), concept(5, ['quiz'])])
    const after = snap([concept(1, ['quiz']), concept(2, ['quiz', 'explanation']), concept(3, ['quiz']), concept(4, []), concept(5, ['quiz'])])
    const diff = diffProgress(before, after)
    expect(diff.dots.map(d => d.change)).toEqual(['lit', 'deepened', 'dimmed', 'unlit', 'none'])
    expect(diff.litNames).toEqual(['C1'])
    expect([diff.observedBefore, diff.observedAfter, diff.total]).toEqual([4, 4, 5])
    expect(diff.changed).toBe(true)
  })

  it('draws a ring only when attention appears, and reports practice-again', () => {
    const before = snap([concept(1, ['quiz'], null, '2026-10-14T08:00:00Z'), concept(2, ['quiz'], 'due')])
    const after = snap([concept(1, ['quiz'], 'missed', '2026-10-15T08:00:00Z'), concept(2, ['quiz'], 'due')])
    const diff = diffProgress(before, after)
    expect(diff.dots.map(d => d.attentionNew)).toEqual([true, false])
    expect(diff.attentionNames).toEqual(['C1', 'C2'])
    expect(diff.againCount).toBe(1)
  })

  it('is static without a before snapshot and flags chapters without concepts', () => {
    expect(diffProgress(null, snap([concept(1, ['quiz'])])).changed).toBe(false)
    expect(diffProgress(null, snap([], 'no_concepts')).noConcepts).toBe(true)
  })

  it('keeps the wave short and the names list to one line', () => {
    expect(staggerFor(1)).toBe(0)
    expect(staggerFor(15) * 14).toBeLessThanOrEqual(640)
    expect(joinNames(['a', 'b', 'c', 'd'], 3, '、')).toEqual({ shown: 'a、b、c', rest: 1 })
  })

  it('glows only concepts that moved since the last visit, never on first sight', () => {
    const now = [{ chapter_id: 7, concepts: [concept(1, ['quiz', 'review']), concept(2, ['quiz'])] },
      { chapter_id: 8, concepts: [concept(3, ['quiz'])] }]
    const glow = glowSinceLastVisit({ '7': { '1': 1, '2': 1 } }, now)
    expect([...glow.get(7)!]).toEqual([1])
    expect(glow.has(8)).toBe(false)
  })
})

describe('ConceptProgress', () => {
  it('never renders a percentage and shows the honest count and summary', () => {
    const before = snap([concept(1, []), concept(2, ['explanation'])])
    const after = snap([concept(1, ['quiz'], 'missed'), concept(2, ['explanation', 'quiz'])])
    const html = renderToStaticMarkup(<TooltipProvider><ConceptProgress before={before} after={after} /></TooltipProvider>)
    expect(html).not.toContain('%')
    expect(html).toContain('这次新练到')
    expect(html).toContain('C1')
    expect(html).toContain('1 个要再看看')
    expect(html).toContain('data-phase="done"')
  })

  it('offers the extraction action when a chapter has no concepts', () => {
    const html = renderToStaticMarkup(<TooltipProvider>
      <ConceptProgress after={snap([], 'no_concepts')} emptyAction={<button>拆出知识点</button>} />
    </TooltipProvider>)
    expect(html).toContain('这一章还没拆出知识点')
    expect(html).toContain('拆出知识点</button>')
  })

  it('mini dots render nothing without concepts', () => {
    expect(renderToStaticMarkup(<ConceptDotsMini after={snap([], 'no_concepts')} />)).toBe('')
  })
})

describe('ConceptProgress playback', () => {
  let host: HTMLDivElement
  beforeEach(() => {
    vi.useFakeTimers()
    sessionStorage.clear()
    host = document.createElement('div')
    document.body.appendChild(host)
    ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  })
  afterEach(() => {
    vi.useRealTimers()
    host.remove()
  })

  it('plays once per key, then settles and does not replay on remount', async () => {
    const before = snap([concept(1, [])])
    const after = snap([concept(1, ['quiz'])])
    const root = createRoot(host)
    const view = () => <TooltipProvider><ConceptProgress before={before} after={after} playKey="attempt-1" /></TooltipProvider>
    await act(async () => { root.render(view()) })
    // jsdom has no IntersectionObserver, so playback starts immediately.
    expect(host.querySelector('[data-phase]')?.getAttribute('data-phase')).toBe('play')
    expect(host.querySelector('[data-change="lit"]')).not.toBeNull()
    await act(async () => { vi.advanceTimersByTime(4000) })
    expect(host.querySelector('[data-phase]')?.getAttribute('data-phase')).toBe('done')
    expect(host.querySelector('[aria-live]')?.textContent).toContain('已练过 1 / 1 个知识点')
    await act(async () => { root.unmount() })
    const again = createRoot(host)
    await act(async () => { again.render(view()) })
    expect(host.querySelector('[data-phase]')?.getAttribute('data-phase')).toBe('done')
    await act(async () => { again.unmount() })
  })
})
