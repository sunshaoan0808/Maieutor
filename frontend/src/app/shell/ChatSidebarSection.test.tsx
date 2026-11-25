import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  listConversations: vi.fn(),
  listProjects: vi.fn(),
  createProject: vi.fn(),
  updateProject: vi.fn(),
  getProject: vi.fn(),
  batchUpdateProjectMaterials: vi.fn(),
  deleteProject: vi.fn(),
  updateConversation: vi.fn(),
  deleteConversation: vi.fn(),
}))
vi.mock('../../services/conversationApi', () => api)
const materials = vi.hoisted(() => ({ listMaterials: vi.fn() }))
vi.mock('../../services/materialApi', () => materials)

import { ChatSidebarSection } from './ChatSidebarSection'

let host: HTMLDivElement
let root: Root
let client: QueryClient
const project = {
  id: 12, name: 'RAG 学习', description: null, default_instructions: null,
  is_archived: false, color: '#abcabc', conversation_count: 1,
  created_at: '', updated_at: '',
}
const conversation = {
  id: 3, title: '检索入门', project_id: 12, is_pinned: false, is_archived: false,
  summary: null, created_at: '', updated_at: '',
}

async function render() {
  await act(async () => {
    root.render(<QueryClientProvider client={client}>
      <ChatSidebarSection ready pathname="/" onGo={vi.fn()} />
    </QueryClientProvider>)
  })
}
async function flush() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) }) }
function buttonByText(label: string): HTMLButtonElement {
  const button = Array.from(host.querySelectorAll('button')).find(el => el.textContent?.trim() === label || el.textContent?.trim().startsWith(label))
  if (!button) throw new Error('Missing button: ' + label)
  return button
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.listProjects.mockResolvedValue([project])
  api.getProject.mockResolvedValue({ ...project, material_ids: [15] })
  api.updateProject.mockResolvedValue(project)
  api.updateConversation.mockResolvedValue(conversation)
  api.batchUpdateProjectMaterials.mockResolvedValue(true)
  materials.listMaterials.mockResolvedValue([
    { id: 15, title: 'LangGraph 入门' }, { id: 16, title: 'RAG 实践' },
  ])
  api.listConversations.mockImplementation(async (options: { archived?: boolean; project_id?: number }) =>
    options.archived ? [{ ...conversation, is_archived: true }] : [conversation])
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

it('shows project filters and requests only archived conversations when selected', async () => {
  await render()
  await flush()
  expect(buttonByText('检索入门')).toBeTruthy()
  expect(buttonByText('RAG 学习')).toBeTruthy()
  await act(async () => { buttonByText('归档').click() })
  await flush()
  expect(api.listConversations).toHaveBeenCalledWith(expect.objectContaining({ archived: true }))
  await act(async () => { buttonByText('RAG 学习').click() })
  await flush()
  expect(api.listConversations).toHaveBeenCalledWith(expect.objectContaining({ project_id: 12, archived: true }))
})

it('opens the create-project dialog with project instructions', async () => {
  await render()
  await act(async () => { host.querySelector<HTMLButtonElement>('button[aria-label="新建项目"]')?.click() })
  expect(document.body.textContent).toContain('新建项目')
  expect(document.body.textContent).toContain('项目专属指令')
  expect(document.body.querySelector<HTMLInputElement>('input[placeholder="例如：Agent 学习"]')).not.toBeNull()
})

it('opens a conversation management menu with archive and move actions', async () => {
  await render()
  await flush()
  const trigger = host.querySelector<HTMLButtonElement>('button[aria-label="管理对话：检索入门"]')
  expect(trigger).not.toBeNull()
  // Radix opens keyboard menus on ArrowDown; unlike a browser pointer, this
  // works predictably under jsdom and exercises the production menu.
  await act(async () => {
    trigger!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
  })
  expect(document.body.textContent).toContain('移动到项目 / 分类')
  expect(document.body.textContent).toContain('归档对话')
  expect(document.body.textContent).toContain('永久删除')
})

it('edits project color and saves multiple material attachments without removing existing links', async () => {
  await render()
  await flush()
  const trigger = host.querySelector<HTMLButtonElement>('button[aria-label="管理项目：RAG 学习"]')!
  await act(async () => { trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true })) })
  const edit = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(el => el.textContent?.includes('编辑项目'))
  expect(edit).toBeTruthy()
  await act(async () => { edit!.click() })
  await flush()
  expect(api.getProject).toHaveBeenCalledWith(12)
  expect(materials.listMaterials).toHaveBeenCalled()
  const nextColor = document.querySelector<HTMLButtonElement>('button[aria-label="选择颜色 #16a34a"]')!
  expect(nextColor).toBeTruthy()
  await act(async () => { nextColor.click() })
  expect(nextColor.getAttribute('aria-pressed')).toBe('true')
  const checkbox = [...document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')]
    .find(input => input.closest('label')?.textContent?.includes('RAG 实践'))!
  expect(checkbox.checked).toBe(false)
  await act(async () => { checkbox.click() })
  const save = [...document.querySelectorAll<HTMLButtonElement>('button')].find(el => el.textContent?.trim() === '保存')!
  await act(async () => { save.click(); await new Promise(resolve => setTimeout(resolve, 40)) })
  expect(api.updateProject).toHaveBeenCalledWith(12, expect.objectContaining({ color: '#16a34a' }))
  expect(api.batchUpdateProjectMaterials).toHaveBeenCalledWith(12, [16], [])
})

it('drags an existing conversation into a project without deleting it', async () => {
  api.listConversations.mockResolvedValue([{ ...conversation, project_id: null }])
  await render()
  await flush()
  const row = host.querySelector<HTMLElement>('[draggable="true"]')!
  const transfer = { effectAllowed: '', dropEffect: '', setData: vi.fn(), getData: vi.fn() }
  const drag = new Event('dragstart', { bubbles: true, cancelable: true })
  Object.defineProperty(drag, 'dataTransfer', { value: transfer })
  await act(async () => { row.dispatchEvent(drag) })
  const drop = new Event('drop', { bubbles: true, cancelable: true })
  Object.defineProperty(drop, 'dataTransfer', { value: transfer })
  const target = host.querySelector<HTMLElement>('[title="RAG 学习"]')!
  await act(async () => { target.dispatchEvent(drop); await new Promise(resolve => setTimeout(resolve, 30)) })
  expect(api.updateConversation).toHaveBeenCalledWith(3, { project_id: 12 })
})
