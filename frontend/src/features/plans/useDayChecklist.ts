import { useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { qk } from '../../app/queryClient'
import { tr } from '../../i18n'
import { ApiRequestError } from '../../services/apiClient'
import { getPlan, savePlan } from '../../services/planApi'
import { toast } from '../../ui'
import { appendTasks, toggleLine } from './planModel'

/** Today and the utility rail edit the same versioned Markdown checklist. */
export function useDayChecklist(day: string, content: string, version: number, loading: boolean) {
  const qc = useQueryClient()
  const taskInput = useRef<HTMLInputElement>(null)
  const composing = useRef(false)
  const edit = useRef(0)
  const [text, setText] = useState('')
  const [planWrite, setPlanWrite] = useState<'add' | number | null>(null)

  const persist = async (action: 'add' | number) => {
    if (planWrite !== null || loading) return false
    const build = (current: string) => {
      if (action === 'add') return appendTasks(current, [text.trim()])
      // A retry must never check a different line or undo another tab's edit.
      if (current !== content && current.split('\n')[action] !== content.split('\n')[action]) {
        throw new Error(tr('计划已更新，请重新选择任务'))
      }
      return toggleLine(current, action)
    }
    setPlanWrite(action)
    const key = ['plans', 'day', day]
    try {
      let saved
      try {
        saved = await savePlan(day, build(content), version)
      } catch (error) {
        if (!(error instanceof ApiRequestError) || error.status !== 409) throw error
        const fresh = await getPlan(day)
        qc.setQueryData(key, fresh)
        saved = await savePlan(day, build(fresh.content), fresh.version ?? 0)
      }
      qc.setQueryData(key, saved)
      void qc.invalidateQueries({ queryKey: ['plans'], predicate: q => q.queryKey[1] !== 'day' })
      void qc.invalidateQueries({ queryKey: qk.dailyTasks(day) })
      return true
    } catch (error) {
      toast.error(error instanceof Error ? error.message : tr('同步今日任务失败'), {
        description: action === 'add' ? text : undefined,
      })
      return false
    } finally {
      setPlanWrite(null)
    }
  }

  const addTask = async (event: FormEvent) => {
    event.preventDefault()
    if (!text.trim() || composing.current || planWrite !== null || loading) return
    // Selecting the submitted text allows immediate typing without clearing a
    // failed submission. A late response must never erase the next draft.
    taskInput.current?.focus({ preventScroll: true })
    taskInput.current?.select()
    const submitted = edit.current
    if (await persist('add') && edit.current === submitted && !composing.current) setText('')
  }

  return {
    planWrite, addTask, toggleTask: (line: number) => persist(line), taskInput, composing,
    inputProps: {
      ref: taskInput,
      value: text,
      onChange: (e: ChangeEvent<HTMLInputElement>) => { edit.current++; setText(e.target.value) },
      onCompositionStart: () => { composing.current = true },
      onCompositionEnd: () => { composing.current = false },
      onBlur: () => { composing.current = false },
    },
  }
}
