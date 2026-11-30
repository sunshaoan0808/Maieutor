import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const convApi = vi.hoisted(() => ({
  getProject: vi.fn(),
  listConversations: vi.fn(),
  addProjectMaterial: vi.fn(),
  removeProjectMaterial: vi.fn(),
  batchUpdateProjectMaterials: vi.fn(),
}))
vi.mock('../../services/conversationApi', () => convApi)

const matApi = vi.hoisted(() => ({
  listMaterials: vi.fn(),
  uploadMaterial: vi.fn(),
}))
vi.mock('../../services/materialApi', () => matApi)

import { ProjectWorkspace } from './ProjectWorkspace'

let host: HTMLDivElement
let root: Root
let client: QueryClient

const sampleProject = {
  id: 7,
  name: '测试',
  description: '聚焦 Agent 项目实践',
  default_instructions: '优先引用本项目资料',
  is_archived: false,
  color: '#1890ff',
  conversation_count: 0,
  material_ids: [101],
  created_at: '2026-11-26T00:00:00Z',
  updated_at: '2026-11-26T00:00:00Z',
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  convApi.getProject.mockResolvedValue(sampleProject)
  convApi.listConversations.mockResolvedValue([])
  convApi.batchUpdateProjectMaterials.mockResolvedValue(true)
  convApi.addProjectMaterial.mockResolvedValue(true)
  convApi.removeProjectMaterial.mockResolvedValue(true)
  matApi.listMaterials.mockResolvedValue([
    { id: 101, title: 'LangGraph 架构笔记', file_type: 'md', created_at: '', updated_at: '' },
    { id: 102, title: 'RAG 评测手册', file_type: 'pdf', created_at: '', updated_at: '' },
  ])
  matApi.uploadMaterial.mockResolvedValue({
    id: 103,
    title: '新上传讲义.pdf',
    file_type: 'pdf',
    duplicate: false,
    created_at: '',
    updated_at: '',
  })

  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
})

async function flush() {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 40))
  })
}

it('shows project header, composer slot, empty chats tab, and manages sources from library', async () => {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <ProjectWorkspace
          project={sampleProject}
          composer={<div data-testid="composer">在“测试”中新建聊天</div>}
          onOpenConversation={vi.fn()}
          onEditProject={vi.fn()}
          onOpenReader={vi.fn()}
          onExitProject={vi.fn()}
        />
      </QueryClientProvider>,
    )
  })
  await flush()

  expect(host.textContent).toContain('测试')
  expect(host.textContent).toContain('在“测试”中新建聊天')
  expect(host.textContent).toContain('暂无聊天')

  const sourcesTab = [...host.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(el =>
    el.textContent?.includes('来源'),
  )!
  await act(async () => {
    sourcesTab.click()
  })
  await flush()

  expect(host.textContent).toContain('LangGraph 架构笔记')
  expect(host.textContent).toContain('优先引用本项目资料')

  const pickBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(el =>
    el.textContent?.includes('从资料库选择'),
  )!
  await act(async () => {
    pickBtn.click()
  })
  expect(host.textContent).toContain('RAG 评测手册')

  const attachBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(el => el.textContent?.trim() === '关联')!
  await act(async () => {
    attachBtn.click()
  })
  await flush()
  expect(convApi.batchUpdateProjectMaterials).toHaveBeenCalledWith(7, [102], [])
})
