import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider, toast } from '../../ui'
import { useShell } from '../../app/shell/shellStore'
import { ConflictDialog } from './ConflictDialog'

const mockState = vi.hoisted(() => ({
  entries: [] as Array<Record<string, unknown>>,
}))

vi.mock('dexie-react-hooks', () => ({
  useLiveQuery: () => mockState.entries,
}))
vi.mock('../../sync/SyncEngine', () => ({
  syncEngine: { resolveConflict: vi.fn().mockResolvedValue(undefined) },
}))

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  useShell.setState({ conflictsOpen: true })
  mockState.entries = [
    {
      module: 'notes',
      item: {
        _localId: 'note-1',
        _conflictAt: '2026-11-29T08:00:00Z',
        _conflictServerData: null,
        title: '强化学习笔记',
        content: '第一行公共内容\n本机新增的详细推导过程\n结尾总结',
      },
      server: {
        title: '强化学习笔记',
        content: '第一行公共内容\n云端修改后的简要公式\n结尾总结',
      },
    },
  ]
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('provides collapsible full-text diff preview and local backup copy for note conflicts', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', {
    value: { writeText },
    configurable: true,
  })
  const successSpy = vi.spyOn(toast, 'success')

  await act(async () => {
    root.render(
      <TooltipProvider>
        <ConflictDialog />
      </TooltipProvider>,
    )
  })

  const dialog = document.querySelector('[role="dialog"]')!
  expect(dialog.textContent).toContain('第 2 行起有差异')
  expect(dialog.textContent).not.toContain('本机差异片段')

  const expandBtn = Array.from(dialog.querySelectorAll('button')).find(b => b.textContent?.includes('展开全文对比'))!
  await act(async () => {
    expandBtn.click()
  })

  expect(dialog.textContent).toContain('本机差异片段')
  expect(dialog.textContent).toContain('本机新增的详细推导过程')
  expect(dialog.textContent).toContain('云端修改后的简要公式')
  expect(dialog.textContent).toContain('本机全文')
  expect(dialog.textContent).toContain('云端全文')

  const copyBtn = Array.from(dialog.querySelectorAll('button')).find(b => b.textContent?.includes('复制本机内容备份'))!
  await act(async () => {
    copyBtn.click()
    await Promise.resolve()
  })

  expect(writeText).toHaveBeenCalledWith('# 强化学习笔记\n\n第一行公共内容\n本机新增的详细推导过程\n结尾总结')
  expect(successSpy).toHaveBeenCalledWith('已复制本机笔记备份')
})
