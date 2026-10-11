import { describe, expect, it } from 'vitest'
import { filterByName, isRunning, readinessOf, score, statusMeta } from './labModel'

describe('statusMeta', () => {
  it('maps known statuses and falls back to the raw value', () => {
    expect(statusMeta('pending')).toEqual({ label: '待审核', tone: 'warning' })
    expect(statusMeta('weird')).toEqual({ label: 'weird', tone: 'neutral' })
    expect(statusMeta(null).label).toBe('unknown')
  })
})

describe('isRunning', () => {
  it('treats only non-terminal runs as running', () => {
    expect(isRunning({ id: 1, extractor_type: 'rules', status: 'queued' })).toBe(true)
    expect(isRunning({ id: 1, extractor_type: 'rules', status: 'partial' })).toBe(false)
    expect(isRunning(null)).toBe(false)
  })
})

describe('readinessOf', () => {
  it('prefers the effective backend and defaults to sql', () => {
    expect(readinessOf(null)).toEqual({ enabled: false, backend: 'sql', primaryReady: false, servingReady: false, caughtUp: false })
    const r = readinessOf({
      enabled: true,
      semantic_auto_resolve_enabled: false,
      counts: { sources: 0, claims: 0, confirmed_claim_links: 0, resolution_candidates: 0, pending_resolution: 0 },
      graph_runtime: { configured_backend: 'sql', effective_backend: 'neo4j', primary_ready: true, projection: { caught_up: true } },
    })
    expect(r).toEqual({ enabled: true, backend: 'neo4j', primaryReady: true, servingReady: false, caughtUp: true })
  })
})

describe('score', () => {
  it('formats finite numbers only', () => {
    expect(score(0.12345)).toBe('0.12')
    expect(score(undefined)).toBe('—')
    expect(score(Number.NaN)).toBe('—')
  })
})

describe('filterByName', () => {
  const items = [{ name: 'Tool Calling' }, { name: 'Agent Runtime' }, { name: '工具调用' }]
  it('matches case-insensitively and caps the result', () => {
    expect(filterByName(items, 'tool')).toEqual([{ name: 'Tool Calling' }])
    expect(filterByName(items, '  ')).toHaveLength(3)
    expect(filterByName(items, '', 2)).toHaveLength(2)
  })
})
