import { useCallback, useMemo, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { qk } from '../../app/queryClient'
import { toast } from '../../ui/toast'
import { localDay } from '../../lib/dates'
import { createMaterial } from '../../services/materialApi'
import { createNote } from '../../services/noteApi'
import { adoptServerNote } from '../../sync/adoptServerNote'
import { tr } from '../../i18n'

interface SplitDraft {
  title: string
  content: string
}

const QUICK_NOTE_STORAGE_KEY = 'mx_rail_quick_note'

function readSplitDraft(): SplitDraft {
  try {
    const raw = localStorage.getItem(QUICK_NOTE_STORAGE_KEY)
    if (!raw) return { title: '', content: '' }
    const parsed = JSON.parse(raw) as Partial<SplitDraft> | null
    return {
      title: typeof parsed?.title === 'string' ? parsed.title : '',
      content: typeof parsed?.content === 'string' ? parsed.content : '',
    }
  } catch {
    return { title: '', content: '' }
  }
}

function writeSplitDraft(draft: SplitDraft): void {
  try {
    if (!draft.title.trim() && !draft.content.trim()) {
      localStorage.removeItem(QUICK_NOTE_STORAGE_KEY)
    } else {
      localStorage.setItem(QUICK_NOTE_STORAGE_KEY, JSON.stringify(draft))
    }
  } catch {
    // Ignore storage unavailability in private browsing contexts.
  }
}

function deriveSplitDraftTitle(title: string, content: string, today: string): string {
  const cleanTitle = title.trim()
  if (cleanTitle) return cleanTitle
  const firstLine = content
    .split('\n')
    .map(line => line.replace(/^#+\s*/, '').trim())
    .find(Boolean)
  if (firstLine) return firstLine.slice(0, 48)
  return `分栏笔记 ${today}`
}

export function useSplitNoteDraft() {
  const navigate = useNavigate()
  const location = useLocation()
  const qc = useQueryClient()
  const today = localDay()
  const [noteDraft, setNoteDraft] = useState<SplitDraft>(readSplitDraft)
  const [savingNoteTarget, setSavingNoteTarget] = useState<'note' | 'material' | null>(null)
  const savingNote = savingNoteTarget !== null
  const hasNoteDraft = Boolean(noteDraft.title.trim() || noteDraft.content.trim())

  const noteContext = useMemo(() => {
    const params = new URLSearchParams(location.search)
    const rawMat = location.pathname === '/materials' ? Number(params.get('id')) : Number.NaN
    const materialId = Number.isInteger(rawMat) && rawMat > 0 ? rawMat : undefined
    const convMatch = /^\/conversations\/(\d+)$/.exec(location.pathname)
    const conversationId = convMatch ? Number(convMatch[1]) : undefined
    return { materialId, conversationId }
  }, [location.pathname, location.search])

  const updateNoteDraft = useCallback((patch: Partial<SplitDraft>) => {
    setNoteDraft(prev => {
      const next = { ...prev, ...patch }
      writeSplitDraft(next)
      return next
    })
  }, [])

  const handleSaveSplitDraft = async (target: 'note' | 'material' = 'note') => {
    if (savingNote || !hasNoteDraft) return
    setSavingNoteTarget(target)
    try {
      const title = deriveSplitDraftTitle(noteDraft.title, noteDraft.content, today)
      const content = noteDraft.content.trim()
      if (target === 'note') {
        const links = noteContext.conversationId
          ? [{ link_type: 'conversation', link_id: noteContext.conversationId }]
          : undefined
        const saved = await createNote({
          title,
          content,
          note_type: 'general',
          material_id: noteContext.materialId ?? null,
          tags: ['分栏笔记'],
          ...(links ? { links } : {}),
        })
        if (!saved) throw new Error(tr('保存笔记失败'))
        await adoptServerNote(saved)
        void qc.invalidateQueries({ queryKey: ['notes'] })
        toast.success(tr('已保存到笔记'), {
          description: saved.title,
          actions: [
            {
              label: tr('打开笔记'),
              onClick: () => navigate(`/notes?noteId=${saved.id}`),
              variant: 'secondary',
            },
          ],
        })
      } else {
        const saved = await createMaterial({
          title,
          content,
          file_type: 'md',
        })
        void qc.invalidateQueries({ queryKey: qk.materials })
        toast.success(tr('已保存到资料库'), {
          description: saved.title,
          actions: [
            {
              label: tr('打开资料'),
              onClick: () => navigate(`/materials?id=${saved.id}`),
              variant: 'secondary',
            },
          ],
        })
      }
      // A save may finish after the user has continued typing.
      setNoteDraft(current => {
        if (current !== noteDraft) return current
        const empty = { title: '', content: '' }
        writeSplitDraft(empty)
        return empty
      })
    } catch (error) {
      const message = tr('保存笔记失败')
      toast.error(error instanceof Error ? error.message : message)
    } finally {
      setSavingNoteTarget(null)
    }
  }

  return { ...noteDraft, update: updateNoteDraft, save: handleSaveSplitDraft, savingNoteTarget, hasNoteDraft }
}
