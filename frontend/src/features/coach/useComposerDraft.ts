import { useLayoutEffect, useRef, useState } from 'react'

// Preserve at most one earlier unsent draft alongside an incoming handoff
// (or an edited handoff). Never persist empty edits into the companion key.
interface Draft {
  key: string
  stashed: string | null
  text: string
  isPrefill: boolean
  clearedAfterSubmit: boolean
}

function readStoredString(key: string): string {
  try {
    return localStorage.getItem(key) ?? ''
  } catch {
    return ''
  }
}

function readStoredEdit(key: string): string {
  try {
    const raw = localStorage.getItem(`${key}:edits`)
    if (!raw) return ''
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return ''
    for (let i = parsed.length - 1; i >= 0; i -= 1) {
      const item = parsed[i]
      if (typeof item === 'string' && item.length > 0) return item
    }
  } catch {
    /* Storage unavailable or invalid; keep any readable original. */
  }
  return ''
}

function load(key: string): Draft {
  const primary = readStoredString(key)
  const edited = readStoredEdit(key)
  if (primary && edited) {
    return { key, stashed: primary, text: edited, isPrefill: false, clearedAfterSubmit: false }
  }
  if (primary) {
    return { key, stashed: null, text: primary, isPrefill: false, clearedAfterSubmit: false }
  }
  if (edited) {
    return { key, stashed: null, text: edited, isPrefill: false, clearedAfterSubmit: false }
  }
  return { key, stashed: null, text: '', isPrefill: false, clearedAfterSubmit: false }
}

function persist(d: Draft): void {
  try {
    if (d.stashed) {
      localStorage.setItem(d.key, d.stashed)
      if (!d.isPrefill && d.text.length > 0) {
        localStorage.setItem(`${d.key}:edits`, JSON.stringify([d.text]))
      } else {
        localStorage.removeItem(`${d.key}:edits`)
      }
      return
    }
    localStorage.removeItem(`${d.key}:edits`)
    if (!d.isPrefill) {
      if (d.text.length > 0) localStorage.setItem(d.key, d.text)
      else localStorage.removeItem(d.key)
    }
  } catch {
    /* Drafts still work in memory when storage is unavailable. */
  }
}

export function useComposerDraft(key: string) {
  const [draft, setDraft] = useState<Draft>(() => load(key))
  const current = useRef(draft)

  function show(next: Draft) {
    current.current = next
    setDraft(next)
  }

  useLayoutEffect(() => {
    // Switching conversation/project scope reloads that scope's persisted draft.
    if (current.current.key !== key) show(load(key))
  }, [key])

  function fill(incoming: string) {
    const cur = current.current
    let nextStashed = cur.stashed
    let shouldPersistStashed = false
    if (!cur.isPrefill && cur.text.trim().length > 0) {
      if (cur.text === incoming) {
        nextStashed = cur.stashed === incoming ? null : cur.stashed
      } else {
        nextStashed = cur.text
        shouldPersistStashed = true
      }
    } else if (cur.stashed === incoming) {
      nextStashed = null
    }
    const next: Draft = {
      key: cur.key,
      stashed: nextStashed,
      text: incoming,
      isPrefill: true,
      clearedAfterSubmit: false,
    }
    if (shouldPersistStashed) persist(next)
    show(next)
  }

  function edit(value: string) {
    const cur = current.current
    const next: Draft = {
      key: cur.key,
      stashed: cur.stashed,
      text: value,
      isPrefill: false,
      clearedAfterSubmit: false,
    }
    persist(next)
    show(next)
  }

  // Restore the preserved draft. If the learner has hand-edited non-empty text
  // on top of a stashed draft, swap the two so neither draft is lost.
  function restore(): string {
    const cur = current.current
    if (!cur.stashed) return cur.text
    const target = cur.stashed
    const hasEditedWork = !cur.isPrefill && cur.text.trim().length > 0 && cur.text !== target
    const next: Draft = {
      key: cur.key,
      stashed: hasEditedWork ? cur.text : null,
      text: target,
      isPrefill: false,
      clearedAfterSubmit: false,
    }
    persist(next)
    show(next)
    return target
  }

  function dismissStashed() {
    const cur = current.current
    if (!cur.stashed) return
    const next: Draft = {
      key: cur.key,
      stashed: null,
      text: cur.text,
      isPrefill: cur.isPrefill,
      clearedAfterSubmit: false,
    }
    persist(next)
    show(next)
  }

  // Called with the render snapshot that was actually submitted. Clears the
  // input immediately without flashing a stashed draft back into the box,
  // while keeping any stashed original safely persisted in localStorage.
  function commitSend() {
    if (current.current !== draft && current.current.key === draft.key) return
    const { key: snapKey, stashed, text, isPrefill } = draft
    try {
      if (stashed) {
        if (!isPrefill && readStoredEdit(snapKey) === text) {
          localStorage.removeItem(`${snapKey}:edits`)
        }
      } else if (!isPrefill && readStoredString(snapKey) === text) {
        localStorage.removeItem(snapKey)
      }
    } catch {
      /* ignore storage errors */
    }
    if (current.current === draft) {
      show({
        key: snapKey,
        stashed,
        text: '',
        isPrefill: false,
        clearedAfterSubmit: Boolean(stashed),
      })
    }
  }

  return {
    text: draft.text,
    stashed: draft.stashed,
    isPrefill: draft.isPrefill,
    clearedAfterSubmit: draft.clearedAfterSubmit,
    fill,
    edit,
    restore,
    dismissStashed,
    commitSend,
  }
}
