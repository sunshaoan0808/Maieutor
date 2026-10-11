import { useCallback, useEffect, useMemo, useReducer, useRef } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { getPlan, readPlanDraft, savePlan, writePlanDraft, type PlanItem } from '../../services/planApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { captureApiSession } from '../../services/sessionScope'

export type SaveState = 'saved' | 'dirty' | 'saving' | 'error' | 'conflict'
const AUTOSAVE_MS = 900

/** Each document owns its draft, base version and serialized save flight. */
export function usePlanDoc(day: string, serverPlan: PlanItem | undefined, ready: boolean, rangeKey: readonly unknown[]) {
  const qc = useQueryClient()
  const [, render] = useReducer(n => n + 1, 0)
  const userId = captureApiSession().userId
  const doc = useMemo(() => {
    const draft = readPlanDraft(day)
    return {
      day, rangeKey, scope: captureApiSession(), content: draft?.content ?? '', version: draft?.version ?? 0,
      dirty: !!draft, restored: !!draft, ready: false, state: (draft ? 'dirty' : 'saved') as SaveState,
      error: null as string | null, conflict: null as PlanItem | null,
      flight: null as Promise<boolean> | null, timer: null as number | null,
    }
  }, [day, userId])
  const active = useRef<typeof doc | null>(doc)
  active.current = doc
  doc.rangeKey = rangeKey
  const publish = useCallback(() => { if (active.current === doc && !doc.scope.signal.aborted) render() }, [doc])
  const persist = useCallback(() => {
    doc.scope.assertActive()
    try {
      writePlanDraft(doc.day, doc.dirty ? { content: doc.content, version: doc.version } : null)
    } catch {
      doc.error = '本机草稿存储失败，请保持页面打开并重试保存'
    }
  }, [doc])

  const loadConflict = useCallback(async () => {
    try {
      const latest = await getPlan(doc.day)
      doc.scope.assertActive()
      doc.conflict = latest
      doc.error = null
    } catch (e) {
      if (!doc.scope.signal.aborted) doc.error = getApiErrorMessage(e, '读取服务器最新计划失败，请重试')
    }
    publish()
  }, [doc, publish])

  const flush = useCallback(async (): Promise<boolean> => {
    if (doc.timer != null) { window.clearTimeout(doc.timer); doc.timer = null }
    if (doc.scope.signal.aborted || !doc.ready || doc.state === 'conflict') return false
    if (doc.flight) return doc.flight
    if (!doc.dirty) return true
    const cacheKey = doc.rangeKey
    const run = async () => {
      // Edits made during a save use the acknowledged version in the next request.
      while (doc.dirty && !doc.scope.signal.aborted) {
        const content = doc.content
        doc.state = 'saving'
        publish()
        try {
          const saved = await savePlan(doc.day, content, doc.version)
          doc.scope.assertActive()
          doc.version = saved.version ?? 0
          if (doc.content === content) {
            doc.content = saved.content
            doc.dirty = false
            doc.restored = false
          }
          doc.error = null
          persist()
          doc.state = doc.dirty ? 'dirty' : 'saved'
          qc.setQueryData<PlanItem[]>(cacheKey, prev => {
            const list = prev ?? []
            return list.some(p => p.date === saved.date) ? list.map(p => p.date === saved.date ? saved : p) : [...list, saved]
          })
          publish()
        } catch (e) {
          if (doc.scope.signal.aborted) return false
          doc.error = getApiErrorMessage(e, '保存失败，草稿保留在本机')
          doc.state = (e as { status?: number }).status === 409 ? 'conflict' : 'error'
          publish()
          if (doc.state === 'conflict') await loadConflict()
          return false
        }
      }
      return !doc.dirty
    }
    doc.flight = run()
    try { return await doc.flight } finally { doc.flight = null }
  }, [doc, loadConflict, persist, publish, qc])

  useEffect(() => {
    if (!ready || doc.scope.signal.aborted || doc.flight) return
    doc.ready = true
    const content = serverPlan?.content ?? ''
    const version = serverPlan?.version ?? 0
    if (!doc.dirty || doc.content === content) {
      doc.content = content
      doc.version = version
      doc.dirty = false
      doc.restored = false
      doc.state = 'saved'
      doc.error = null
      doc.conflict = null
      persist()
    } else if (doc.version !== version) {
      if (doc.timer != null) { window.clearTimeout(doc.timer); doc.timer = null }
      doc.state = 'conflict'
      doc.conflict = serverPlan ?? { date: doc.day, content: '', version: 0 }
    }
    publish()
  }, [doc, ready, serverPlan?.content, serverPlan?.version, persist, publish])

  const setContent = useCallback((next: string | ((prev: string) => string)) => {
    if (doc.scope.signal.aborted || !doc.ready) return
    const content = typeof next === 'function' ? next(doc.content) : next
    if (content === doc.content) return
    doc.content = content
    doc.dirty = true
    doc.error = null
    persist()
    if (doc.state !== 'conflict') {
      doc.state = doc.flight ? 'saving' : 'dirty'
      if (doc.timer != null) window.clearTimeout(doc.timer)
      doc.timer = window.setTimeout(() => void flush(), AUTOSAVE_MS)
    }
    publish()
  }, [doc, flush, persist, publish])

  const keepBoth = useCallback(() => {
    if (!doc.conflict || doc.scope.signal.aborted) return
    doc.content = `${doc.conflict.content}\n\n## 保留的本地草稿（待整理）\n${doc.content.replace(/<!--\s*task:\d+:v\d+\s*-->/g, '')}`
    doc.version = doc.conflict.version ?? 0
    doc.conflict = null
    doc.state = 'dirty'
    doc.error = null
    doc.dirty = true
    persist()
    publish()
    // Let the learner inspect the merge before saving or making another edit.
  }, [doc, persist, publish])

  useEffect(() => {
    active.current = doc
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (!doc.dirty) return
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => {
      window.removeEventListener('beforeunload', onBeforeUnload)
      if (doc.timer != null) window.clearTimeout(doc.timer)
      // Drafts are already durable. Only flush the document this effect owns.
      if (doc.dirty && doc.state !== 'conflict') void flush()
      if (active.current === doc) active.current = null
    }
  }, [doc, flush])

  return {
    content: doc.content, state: doc.state, error: doc.error, conflict: doc.conflict, restored: doc.restored,
    current: () => doc.content, setContent, flush, keepBoth,
    retry: () => doc.state === 'conflict' ? loadConflict() : flush(),
  }
}
