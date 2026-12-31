import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useLocaleStore } from '../../i18n'
import type { AutoFileBatchResponse } from '../../services/materialApi'
import { AutoFilingBar } from './AutoFilingBar'

let root: Root
let host: HTMLDivElement

function findBtn(label: string): HTMLButtonElement {
  const btn = Array.from(host.querySelectorAll<HTMLButtonElement>('button')).find(
    b => b.textContent?.includes(label),
  )
  if (!btn) throw new Error(`Button not found: ${label}`)
  return btn
}

beforeEach(() => {
  vi.clearAllMocks()
  useLocaleStore.setState({ locale: 'zh-CN' })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => { root.unmount() })
  host.remove()
})

describe('AutoFilingBar minimalist Liquid Glass floating bar', () => {
  it('renders quiet in-flight progress while auto-filing runs', async () => {
    await act(async () => {
      root.render(
        <AutoFilingBar
          filingCount={3}
          batch={null}
          undoingKey={null}
          onLocate={vi.fn()}
          onReassign={vi.fn()}
          onUndoAll={vi.fn()}
          onUndoItem={vi.fn()}
          onDismiss={vi.fn()}
        />,
      )
    })
    expect(host.textContent).toContain('正在自动归类 3 份新资料…')
  })

  it('renders single-file summary with folder locate, role badge, reassign, and undo', async () => {
    const onLocate = vi.fn()
    const onReassign = vi.fn()
    const onUndoAll = vi.fn()
    const singleBatch: AutoFileBatchResponse = {
      batch_id: 'fil_single_1',
      status: 'applied',
      skipped_count: 0,
      moved: [
        {
          material_id: 42,
          leaf_title: 'Agent 记忆模拟卷',
          file_type: 'pdf',
          old_title: 'Agent 记忆模拟卷',
          new_title: '深入理解 Agent / Agent 记忆模拟卷',
          target_folder: '深入理解 Agent',
          old_role: 'textbook',
          new_role: 'exam',
          confidence: 0.94,
          reason: '模拟试卷',
        },
      ],
    }

    await act(async () => {
      root.render(
        <AutoFilingBar
          filingCount={0}
          batch={singleBatch}
          undoingKey={null}
          onLocate={onLocate}
          onReassign={onReassign}
          onUndoAll={onUndoAll}
          onUndoItem={vi.fn()}
          onDismiss={vi.fn()}
        />,
      )
    })

    expect(host.textContent).toContain('已自动归入')
    expect(host.textContent).toContain('深入理解 Agent')
    expect(host.textContent).toContain('试卷')

    await act(async () => { findBtn('深入理解 Agent').click() })
    expect(onLocate).toHaveBeenCalledWith(singleBatch.moved[0])

    await act(async () => { findBtn('换位置').click() })
    expect(onReassign).toHaveBeenCalledWith(singleBatch.moved[0])

    await act(async () => { findBtn('撤回').click() })
    expect(onUndoAll).toHaveBeenCalledTimes(1)
  })

  it('expands multi-file destination sheet and supports per-item locate, reassign, and undo', async () => {
    const onUndoItem = vi.fn()
    const onReassign = vi.fn()
    const multiBatch: AutoFileBatchResponse = {
      batch_id: 'fil_multi_2',
      status: 'applied',
      skipped_count: 1,
      moved: [
        {
          material_id: 10,
          leaf_title: '线性代数真题',
          file_type: 'pdf',
          old_title: '线性代数真题',
          new_title: '线性代数 / 线性代数真题',
          target_folder: '线性代数',
          old_role: 'textbook',
          new_role: 'exam',
          confidence: 0.91,
          reason: '真题',
        },
        {
          material_id: 11,
          leaf_title: 'Hooks 复习笔记',
          file_type: 'md',
          old_title: 'Hooks 复习笔记',
          new_title: 'React / Hooks 复习笔记',
          target_folder: 'React',
          old_role: 'notes',
          new_role: 'notes',
          confidence: 0.88,
          reason: '笔记',
        },
      ],
    }

    await act(async () => {
      root.render(
        <AutoFilingBar
          filingCount={0}
          batch={multiBatch}
          undoingKey={null}
          onLocate={vi.fn()}
          onReassign={onReassign}
          onUndoAll={vi.fn()}
          onUndoItem={onUndoItem}
          onDismiss={vi.fn()}
        />,
      )
    })

    expect(host.textContent).toContain('已自动整理 2 份资料到 2 个文件夹')
    await act(async () => { findBtn('查看去向').click() })
    expect(host.textContent).toContain('本次自动整理去向')
    expect(host.textContent).toContain('线性代数真题')
    expect(host.textContent).toContain('Hooks 复习笔记')
    expect(host.textContent).toContain('笔记')

    const undoButtons = Array.from(host.querySelectorAll<HTMLButtonElement>('button')).filter(
      b => b.textContent?.trim() === '撤回',
    )
    expect(undoButtons.length).toBe(2)
    await act(async () => { undoButtons[1].click() })
    expect(onUndoItem).toHaveBeenCalledWith(multiBatch.moved[1])
  })
})
