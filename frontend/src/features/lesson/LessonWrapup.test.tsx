import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LessonWrapup } from './LessonWrapup'

const mocks = vi.hoisted(() => ({
  getChapterWrapup: vi.fn(),
  generateChapterWrapup: vi.fn(),
}))

vi.mock('../../services/wrapupApi', () => ({
  getChapterWrapup: mocks.getChapterWrapup,
  generateChapterWrapup: mocks.generateChapterWrapup,
}))

const chapterId = 10

const wrapupData = {
  chapter_id: chapterId,
  diary_md: '我这一课卡在刮刀角度对锡膏量的影响上，把参数调大反而让焊点变虚焊。',
  group_lines: [
    { speaker: '小陈', text: '这一课的刮刀角度要点没记牢，下回得专门复盘。' },
    { speaker: '老王', text: '确实，印刷参数这块容易踩坑，建议下周加个专项练习。' },
  ],
  next_hook: '下回从「锡膏黏度随温度变化」这句接着问，别光顾着刮刀。',
  degraded: false,
  created_at: '2026-12-11T00:00:00Z',
}

let root: Root
let host: HTMLDivElement
let qc: QueryClient

async function settle() {
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 0))
    })
  }
}

function renderWrapup() {
  return act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/lesson/7/10']}>
          <LessonWrapup chapterId={chapterId} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  vi.clearAllMocks()
  mocks.getChapterWrapup.mockResolvedValue(wrapupData)
  mocks.generateChapterWrapup.mockResolvedValue(wrapupData)
})

afterEach(async () => {
  await act(async () => root.unmount())
  qc.clear()
  host.remove()
})

describe('LessonWrapup', () => {
  it('已有回顾时渲染三块，无输入框，能看到 next_hook 原文与每位说话人名字', async () => {
    await renderWrapup()
    await settle()

    // 无输入框/可编辑区域
    expect(host.querySelector('input, textarea, [contenteditable="true"]')).toBeNull()

    // 能看到 next_hook 原文
    expect(host.textContent).toContain('下回从「锡膏黏度随温度变化」这句接着问，别光顾着刮刀。')

    // 能看到每位说话人名字
    expect(host.textContent).toContain('小陈')
    expect(host.textContent).toContain('老王')

    // 能看到三个区块的标题
    expect(host.textContent).toContain('下回从这里接着问')
    expect(host.textContent).toContain('我这一课')
    expect(host.textContent).toContain('他们下课后聊你')

    // 群聊块标题旁有「单独看」链接指向独立群聊页
    const standalone = [...host.querySelectorAll('a')].find(
      link => link.textContent?.includes('单独看'),
    )
    expect(standalone?.getAttribute('href')).toBe(`/recess/group?chapter=${chapterId}`)
  })

  it('后端 404 时出现「生成结课回顾」按钮；点击后调用 generateChapterWrapup(chapterId, false) 并渲染返回内容', async () => {
    mocks.getChapterWrapup.mockResolvedValue(null)

    await renderWrapup()
    await settle()

    // 出现生成按钮
    const generateBtn = [...host.querySelectorAll('button')].find(
      btn => btn.textContent?.includes('生成结课回顾'),
    )
    expect(generateBtn).toBeTruthy()

    // 点击生成
    await act(async () => generateBtn!.click())
    await settle()

    // 调用了 generateChapterWrapup(chapterId, false)
    expect(mocks.generateChapterWrapup).toHaveBeenCalledWith(chapterId, false)

    // 渲染返回的内容
    expect(host.textContent).toContain('下回从「锡膏黏度随温度变化」这句接着问，别光顾着刮刀。')
    expect(host.textContent).toContain('小陈')
    expect(host.textContent).toContain('老王')
  })

  it('degraded: true 时出现「续接点有一句没在材料里找到出处」这句', async () => {
    const degradedWrapup = { ...wrapupData, degraded: true }
    mocks.getChapterWrapup.mockResolvedValue(degradedWrapup)

    await renderWrapup()
    await settle()

    expect(host.textContent).toContain('续接点有一句没在材料里找到出处，已标注出来。')
  })
})