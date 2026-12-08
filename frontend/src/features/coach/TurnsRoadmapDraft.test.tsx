import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { CoachTurn } from './Turns'

let host: HTMLDivElement
let root: Root
let open = vi.fn<(path: string) => void>()

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  open = vi.fn<(path: string) => void>()
})
afterEach(async () => { await act(async () => root.unmount()); host.remove() })

async function render(content: string) {
  await act(async () => root.render(
    <MemoryRouter><TooltipProvider><CoachTurn
      content={content} onOpenRoadmapDraft={open}
    /></TooltipProvider></MemoryRouter>
  ))
}

it('offers one-click review for an AI-created versioned route draft, not immediate publish', async () => {
  await render('已保存待确认草案，请打开 /roadmap?goal_id=2&draft=22 校对。正式路线没有变化。')
  const btn = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('检查 AI 修改的路线草案'))
  expect(btn).toBeTruthy()
  await act(async () => btn!.click())
  expect(open).toHaveBeenCalledOnce()
  expect(open).toHaveBeenCalledWith('/roadmap?goal_id=2&draft=22')
})

it('does not offer draft publish action without a valid preview link', async () => {
  await render('建议你先学习 Pydantic，再练习 FastAPI。')
  expect(host.textContent).not.toContain('检查 AI 修改的路线草案')
  expect(open).not.toHaveBeenCalled()
})

it('renders lifted evidence ActionStrip above grouped coachTools pill and folds secondary tools into overflow menu', async () => {
  const onQuote = vi.fn()
  const onRegenerate = vi.fn()
  const onBranch = vi.fn()
  const onSideAsk = vi.fn()

  await act(async () => root.render(
    <MemoryRouter>
      <TooltipProvider>
        <CoachTurn
          content="已保存待确认草案，请打开 /roadmap?goal_id=2&draft=22 校对。"
          last
          onOpenRoadmapDraft={open}
          onQuote={onQuote}
          onRegenerate={onRegenerate}
          onBranch={onBranch}
          onSideAsk={onSideAsk}
        />
      </TooltipProvider>
    </MemoryRouter>,
  ))

  const draftStrip = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('检查 AI 修改的路线草案'))!
  expect(draftStrip).toBeTruthy()
  expect(draftStrip.dataset.tone).toBe('evidence')

  const toolbar = host.querySelector('[role="toolbar"][aria-label="回复操作"]')!
  expect(toolbar).not.toBeNull()
  expect(toolbar.contains(draftStrip)).toBe(false)
  expect(toolbar.querySelector('button[aria-label="复制"]')).not.toBeNull()
  expect(toolbar.querySelector('button[aria-label="摘录到笔记"]')).not.toBeNull()
  expect(toolbar.querySelector('button[aria-label="重新生成"]')).not.toBeNull()
  expect(toolbar.querySelector('button[aria-label="更多回复操作"]')).not.toBeNull()
  // Low-frequency actions are folded into the overflow menu rather than cluttering the inline bar
  expect(toolbar.querySelector('button[aria-label="从这里创建分支"]')).toBeNull()
  expect(toolbar.querySelector('button[aria-label="开临时小窗追问概念"]')).toBeNull()
})
