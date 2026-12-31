import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  batch: vi.fn(),
}))
vi.mock('../../services/learningApi', async original => ({
  ...(await original<object>()),
  startBatchLearningPipeline: api.batch,
}))
vi.mock('../learning/PlanProposalSheet', () => ({
  PlanProposalSheet: ({ proposalId }: { proposalId: number | null }) =>
    proposalId ? <div data-testid="proposal-open">{proposalId}</div> : null,
}))
import { MaterialBulkTools } from './MaterialBulkTools'

let host: HTMLDivElement
let root: Root
const onBatchDelete = vi.fn()
const onRequestMove = vi.fn()

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  api.batch.mockReset().mockResolvedValue({
    results: [
      { material_id: 1, material_title: 'Agent 基础', proposal: { id: 53, status: 'draft' }, status: 'ok' },
      { material_id: 2, material_title: '扫描资料', status: 'no_text', proposal: null },
    ],
    total_tasks: 0,
  })
  onBatchDelete.mockReset().mockResolvedValue(undefined)
  onRequestMove.mockReset()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

function clickButton(text: string) {
  const el = [...document.querySelectorAll('button')].find(b => b.textContent?.includes(text))
  expect(el).toBeTruthy()
  el!.click()
}

it('runs batch learning analysis as drafts only and opens proposal confirmation', async () => {
  await act(async () =>
    root.render(
      <TooltipProvider>
        <MaterialBulkTools
          selectedIds={[1, 2]}
          visibleIds={[1, 2]}
          onToggleMode={vi.fn()}
          onSelectVisible={vi.fn()}
          onClear={vi.fn()}
          onRequestMove={onRequestMove}
          onBatchDelete={onBatchDelete}
        />
      </TooltipProvider>,
    ),
  )
  await act(async () => {
    clickButton('批量分析')
    await new Promise(resolve => setTimeout(resolve, 30))
  })
  expect(api.batch).toHaveBeenCalledWith([1, 2])
  expect(document.body.textContent).toContain('扫描资料')
  expect(document.body.textContent).toContain('查看并确认方案')
  await act(async () => clickButton('查看并确认方案'))
  expect(document.querySelector('[data-testid="proposal-open"]')?.textContent).toBe('53')
})

it('supports bulk move and requires explicit confirmation before bulk deleting materials', async () => {
  await act(async () =>
    root.render(
      <TooltipProvider>
        <MaterialBulkTools
          selectedIds={[1, 2]}
          visibleIds={[1, 2]}
          onToggleMode={vi.fn()}
          onSelectVisible={vi.fn()}
          onClear={vi.fn()}
          onRequestMove={onRequestMove}
          onBatchDelete={onBatchDelete}
        />
      </TooltipProvider>,
    ),
  )
  expect(document.body.textContent).not.toContain('归档未分类资料')
  await act(async () => clickButton('移动到文件夹'))
  expect(onRequestMove).toHaveBeenCalledOnce()

  // Select-all and clear actions share the design-system button styling.
  const selectAllBtn = [...document.querySelectorAll('button')].find(b => b.textContent?.includes('全选当前列表'))
  expect(selectAllBtn?.className).toBeTruthy()
  expect(selectAllBtn?.className).not.toBe('')

  await act(async () => clickButton('批量删除'))
  expect(document.body.textContent).toContain('删除选中的 2 份资料')
  expect(document.body.textContent).toContain('你的笔记、学习目标和任务都会保留')
  expect(onBatchDelete).not.toHaveBeenCalled()
  await act(async () => {
    clickButton('确认删除')
    await new Promise(resolve => setTimeout(resolve, 30))
  })
  expect(onBatchDelete).toHaveBeenCalledWith([1, 2])
})
