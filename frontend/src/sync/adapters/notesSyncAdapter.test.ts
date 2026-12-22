import { describe, expect, it } from 'vitest'
import { notesSyncConfig } from './notesSyncAdapter'

describe('notesSyncAdapter source_ref', () => {
  const ref = { v: 1, material_id: 9, chapter_id: 38, page: 12, quote: '原文' }

  it('createBody parses JSON-encoded source_ref from local note record', () => {
    const body = notesSyncConfig.createBody({
      title: '摘录',
      content: '正文',
      source_ref: JSON.stringify(ref),
    })
    expect(body.source_ref).toEqual(ref)
  })

  it('updateBody preserves object source_ref and drops unknown keys', () => {
    const body = notesSyncConfig.updateBody({
      content: '更新',
      source_ref: ref,
      hack: 'x',
    })
    expect(body.source_ref).toEqual(ref)
    expect(body).not.toHaveProperty('hack')
  })

  it('updateBody turns invalid JSON source_ref string into null', () => {
    const body = notesSyncConfig.updateBody({ source_ref: '{bad' })
    expect(body.source_ref).toBeNull()
  })

  it('mapServer serializes server source_ref and keeps null as null', () => {
    const mapped = notesSyncConfig.mapServer({
      id: 1,
      title: 't',
      content: 'c',
      source_ref: ref,
      created_at: '2026-12-22T00:00:00Z',
    })
    expect(mapped.source_ref).toBe(JSON.stringify(ref))
    expect(mapped.title).toBe('t')

    const empty = notesSyncConfig.mapServer({ id: 2, title: 't', content: 'c', source_ref: null })
    expect(empty.source_ref).toBeNull()
  })
})
