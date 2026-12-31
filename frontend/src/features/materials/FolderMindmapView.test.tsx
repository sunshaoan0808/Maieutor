import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider, toast } from '../../ui'
import type { FolderMindmapResponse } from '../../services/materialApi'
import { ApiRequestError } from '../../services/apiClient'

const apiMocks = vi.hoisted(() => ({
  getFolderMindmap: vi.fn(),
  updateFolderMindmap: vi.fn(),
  reorganizeFolderMindmap: vi.fn(),
  exportFolderMindmapToNote: vi.fn(),
  updateMaterialDocRole: vi.fn(),
  getFolderDistillation: vi.fn(),
  triggerFolderDistillation: vi.fn(),
  exportFolderDistillationSkill: vi.fn(),
}))

vi.mock('../../services/materialApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/materialApi')>()
  return {
    ...actual,
    getFolderMindmap: (...args: unknown[]) => apiMocks.getFolderMindmap(...args),
    updateFolderMindmap: (...args: unknown[]) => apiMocks.updateFolderMindmap(...args),
    reorganizeFolderMindmap: (...args: unknown[]) => apiMocks.reorganizeFolderMindmap(...args),
    exportFolderMindmapToNote: (...args: unknown[]) => apiMocks.exportFolderMindmapToNote(...args),
    updateMaterialDocRole: (...args: unknown[]) => apiMocks.updateMaterialDocRole(...args),
    getFolderDistillation: (...args: unknown[]) => apiMocks.getFolderDistillation(...args),
    triggerFolderDistillation: (...args: unknown[]) => apiMocks.triggerFolderDistillation(...args),
    exportFolderDistillationSkill: (...args: unknown[]) => apiMocks.exportFolderDistillationSkill(...args),
  }
})

vi.mock('../../services/noteApi', () => ({ getNote: vi.fn(async () => null) }))
vi.mock('../../sync/SyncEngine', () => ({ syncEngine: { syncAll: vi.fn() } }))

import { FolderMindmapView, folderMindmapQueryKey } from './FolderMindmapView'

function sampleFolderMindmap(overrides: Partial<FolderMindmapResponse> = {}): FolderMindmapResponse {
  return {
    folder_path: '高等数学',
    folder_name: '高等数学',
    mindmap_source:
      'mindmap\n  root((高等数学))\n    微积分教材\n      极限与连续\n    课堂笔记\n      泰勒展开',
    is_custom_edited: false,
    included_count: 2,
    skipped_exam_count: 1,
    skipped_other_count: 0,
    files: [
      {
        id: 101,
        title: '高等数学/微积分教材.pdf',
        display_name: '微积分教材',
        sub_folder: '',
        file_type: 'pdf',
        doc_role: 'textbook',
        doc_role_source: 'auto',
        included: true,
        has_detailed_mindmap: true,
        chapter_count: 8,
        page_count: 240,
      },
      {
        id: 102,
        title: '高等数学/课堂笔记.md',
        display_name: '课堂笔记',
        sub_folder: '笔记',
        file_type: 'md',
        doc_role: 'notes',
        doc_role_source: 'manual',
        included: true,
        has_detailed_mindmap: false,
        chapter_count: 4,
        page_count: null,
      },
      {
        id: 103,
        title: '高等数学/2025期末试卷.pdf',
        display_name: '2025期末试卷',
        sub_folder: '真题',
        file_type: 'pdf',
        doc_role: 'exam',
        doc_role_source: 'auto',
        included: false,
        has_detailed_mindmap: false,
        chapter_count: 0,
        page_count: 8,
      },
    ],
    updated_at: '2026-12-09T04:00:00Z',
    revision: 'v1:folder-snapshot',
    reorganized_by_ai: false,
    ...overrides,
  }
}

let host: HTMLDivElement
let root: Root
let client: QueryClient

async function renderView(folderPath = '高等数学', onBack = vi.fn()) {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <MemoryRouter initialEntries={['/materials?folder_mindmap=' + encodeURIComponent(folderPath)]}>
            <FolderMindmapView folderPath={folderPath} onBack={onBack} />
          </MemoryRouter>
        </TooltipProvider>
      </QueryClientProvider>,
    )
  })
  await act(async () => {
    await new Promise(r => setTimeout(r, 30))
  })
}

function findButton(text: string, container: ParentNode = host): HTMLButtonElement | undefined {
  return [...container.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes(text),
  )
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  apiMocks.getFolderDistillation.mockResolvedValue({
    folder_path: '高等数学',
    ready: true,
    folder: {
      id: 77,
      folder_path: '高等数学',
      status: 'auto_verified',
      summary_index: '贯通极限、连续性与零点存在的核心骨架。',
      payload: {
        mental_models: [{ name: '存在性 vs 唯一性', mechanism: '连续异号仅推存在性', when_to_use: '判零点', pitfalls: [] }],
        concept_chain: ['极限 -> 连续 -> 零点存在'],
        honest_limits: [],
      },
      updated_at: '2026-12-20T06:00:00Z',
    },
    progress: {
      status: 'completed',
      percent: 100,
      total_materials: 2,
      distilled_materials: 2,
      running_count: 0,
      queued_count: 0,
      folder_synthesis_status: 'ready',
      label: '文件夹跨篇蒸馏完成（2/2 份资料）',
      detail: '跨篇合集骨架已合成（1 个全局心智模型）',
      can_trigger: false,
      is_active: false,
    },
    materials: [],
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  vi.restoreAllMocks()
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
})

describe('FolderMindmapView', () => {
  it('renders folder title and auto-skipped exam summary pill', async () => {
    apiMocks.getFolderMindmap.mockResolvedValue(sampleFolderMindmap())
    await renderView()

    expect(apiMocks.getFolderMindmap).toHaveBeenCalledWith('高等数学')
    expect(host.textContent).toContain('高等数学 · 文件夹思维导图')
    expect(host.textContent).toContain('已纳入 2 份教材/笔记 · 自动跳过 1 份试卷')
  })

  it('opens scope popover and toggles inclusion via updateFolderMindmap with explicit overrides', async () => {
    const initial = sampleFolderMindmap()
    apiMocks.getFolderMindmap.mockResolvedValue(initial)
    apiMocks.updateFolderMindmap.mockResolvedValue(
      sampleFolderMindmap({
        included_count: 3,
        skipped_exam_count: 0,
        files: initial.files.map(f => (f.id === 103 ? { ...f, included: true } : f)),
      }),
    )

    await renderView()

    const scopeBtn = findButton('调整纳入范围')
    expect(scopeBtn).toBeTruthy()
    await act(async () => {
      scopeBtn!.click()
    })
    await act(async () => {
      await new Promise(r => setTimeout(r, 20))
    })

    // Popover renders into document.body via Radix portal
    const examCheckbox = document.body.querySelector<HTMLInputElement>(
      'input[type="checkbox"][aria-label*="2025期末试卷"]',
    )
    expect(examCheckbox).toBeTruthy()
    expect(examCheckbox!.checked).toBe(false)
    expect(document.body.textContent).toContain('微积分教材')
    expect(document.body.textContent).toContain('试卷')

    await act(async () => {
      examCheckbox!.click()
    })
    await act(async () => {
      await new Promise(r => setTimeout(r, 20))
    })

    expect(apiMocks.updateFolderMindmap).toHaveBeenCalledWith({
      folder_path: '高等数学',
      included_material_ids: [101, 102, 103],
      excluded_material_ids: [],
      expected_updated_at: initial.revision,
    })
    expect(host.textContent).toContain('已纳入 3 份教材/笔记')
  })

  it('requires confirmation before changing the scope of a saved AI map', async () => {
    const initial = sampleFolderMindmap({ reorganized_by_ai: true })
    apiMocks.getFolderMindmap.mockResolvedValue(initial)
    apiMocks.updateFolderMindmap.mockResolvedValue(sampleFolderMindmap())
    await renderView()
    await act(async () => { findButton('调整纳入范围')!.click() })
    await act(async () => { document.body.querySelector<HTMLInputElement>('input[aria-label*="课堂笔记"]')!.click() })
    expect(document.body.textContent).toContain('清除已保存的 AI 导图')
    expect(apiMocks.updateFolderMindmap).not.toHaveBeenCalled()
    await act(async () => { findButton('替换并合并', document.body)!.click() })
    expect(apiMocks.updateFolderMindmap).toHaveBeenCalledWith({
      folder_path: '高等数学', included_material_ids: [101], excluded_material_ids: [102, 103],
      expected_updated_at: initial.revision,
    })
  })

  it('protects ambiguous legacy rows marked both edited and AI-generated', async () => {
    apiMocks.getFolderMindmap.mockResolvedValue(sampleFolderMindmap({ is_custom_edited: true, reorganized_by_ai: true }))
    await renderView()
    await act(async () => { findButton('AI 按知识逻辑重组')!.click() })
    expect(apiMocks.reorganizeFolderMindmap).not.toHaveBeenCalled()
    expect(host.textContent).toContain('已手动编辑')
    expect(host.textContent).toContain('已保留手动编辑的导图')
    expect(host.textContent).not.toContain('AI 逻辑重组')
  })

  it('triggers AI reorganize and shows gentle fallback notice when reorganized_by_ai is false', async () => {
    apiMocks.getFolderMindmap.mockResolvedValue(sampleFolderMindmap())
    apiMocks.reorganizeFolderMindmap.mockResolvedValue(
      sampleFolderMindmap({
        reorganized_by_ai: false,
      }),
    )

    await renderView()

    const aiBtn = findButton('AI 按知识逻辑重组')
    expect(aiBtn).toBeTruthy()
    await act(async () => {
      aiBtn!.click()
    })
    await act(async () => {
      await new Promise(r => setTimeout(r, 20))
    })

    expect(apiMocks.reorganizeFolderMindmap).toHaveBeenCalledWith('高等数学')
    expect(host.textContent).toContain('本次未完成重组，已保留原导图。')
    expect(host.textContent).not.toContain('未配置')
  })

  it.each([
    ['unavailable', '没有可用的 AI 模型'],
    ['timeout', '等待模型响应超时'],
    ['failed', 'AI 服务请求失败'],
    ['invalid', '未返回有效的知识分支'],
    ['no_content', '没有可用正文或章节'],
    ['generated', '未返回有效的知识分支'],
  ])('keeps the last valid map for %s with no usable replacement', async (status, message) => {
    const previous = sampleFolderMindmap({ reorganized_by_ai: true })
    apiMocks.getFolderMindmap.mockResolvedValue(previous)
    apiMocks.reorganizeFolderMindmap.mockResolvedValue({
      ...previous, reorganization_status: status, reorganized_by_ai: status === 'generated',
      mindmap_source: 'mindmap\n  root((高等数学))\n    %% 没有知识节点',
    })
    const success = vi.spyOn(toast, 'success')
    await renderView()
    await act(async () => { findButton('AI 按知识逻辑重组')!.click() })
    expect(host.textContent).toContain(message)
    expect(client.getQueryData(folderMindmapQueryKey('高等数学'))).toEqual(previous)
    expect(success).not.toHaveBeenCalled()
  })

  it('shows a concurrent edit instead of the discarded generation and protects the saved version', async () => {
    const previous = sampleFolderMindmap()
    apiMocks.getFolderMindmap.mockResolvedValue(previous)
    apiMocks.reorganizeFolderMindmap.mockResolvedValue({
      ...previous, reorganization_status: 'changed', is_custom_edited: true,
      mindmap_source: 'mindmap\n  root((高等数学))\n    同步后的笔记',
    })
    await renderView()
    await act(async () => { findButton('AI 按知识逻辑重组')!.click() })
    await act(async () => { await new Promise(r => setTimeout(r, 20)) })
    expect(host.textContent).toContain('本次结果未覆盖新版本')
    expect(host.textContent).toContain('已手动编辑')
    await act(async () => { findButton('AI 按知识逻辑重组')!.click() })
    expect(host.textContent).toContain('已保留手动编辑的导图')
    expect(apiMocks.reorganizeFolderMindmap).toHaveBeenCalledTimes(1)
  })

  it('surfaces uncertain delivery without blanking a saved diagram and accepts an explicit valid result', async () => {
    const previous = sampleFolderMindmap()
    apiMocks.getFolderMindmap.mockResolvedValue(previous)
    const updated = { ...previous, source_kind: 'ai', reorganization_status: 'generated', reorganized_by_ai: true,
      mindmap_source: 'mindmap\n  root((高等数学))\n    极限与连续\n      夹逼准则' }
    apiMocks.reorganizeFolderMindmap.mockRejectedValueOnce(new Error('请求超时')).mockResolvedValueOnce(updated)
    const success = vi.spyOn(toast, 'success')
    await renderView()
    await act(async () => { findButton('AI 按知识逻辑重组')!.click() })
    expect(host.textContent).toContain('未能确认重组结果')
    expect(client.getQueryData(folderMindmapQueryKey('高等数学'))).toEqual(previous)
    expect(success).not.toHaveBeenCalled()
    await act(async () => { findButton('AI 按知识逻辑重组')!.click() })
    await act(async () => { await new Promise(r => setTimeout(r, 20)) })
    expect(host.textContent).toContain('AI 逻辑重组')
    expect(host.textContent).not.toContain('已手动编辑')
    expect(success).toHaveBeenCalledTimes(1)
  })

  it('keeps a dirty draft when the server map changes, and blocks stale saves', async () => {
    apiMocks.getFolderMindmap.mockResolvedValue(sampleFolderMindmap())
    await renderView()
    await act(async () => { findButton('编辑导图')!.click() })
    await act(async () => { findButton('源码编辑')!.click() })
    const area = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="编辑文件夹思维导图源码"]')!
    const draft = 'mindmap\n  root((高等数学))\n    尚未保存的注解'
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set?.call(area, draft)
      area.dispatchEvent(new Event('input', { bubbles: true }))
    })
    for (const name of ['AI 按知识逻辑重组', '刷新合并', '导出到笔记', '调整纳入范围']) {
      expect(findButton(name)!.disabled).toBe(true)
    }
    apiMocks.updateFolderMindmap.mockRejectedValueOnce(new ApiRequestError('版本冲突', { status: 409 }))
    apiMocks.getFolderMindmap.mockResolvedValue(sampleFolderMindmap({ revision: 'v1:newer' }))
    await act(async () => { findButton('保存导图')!.click() })
    await act(async () => { await new Promise(r => setTimeout(r, 20)) })
    expect(host.textContent).toContain('导图已在别处更新')
    expect(area.value).toBe(draft)
    expect(findButton('保存导图')!.disabled).toBe(true)
    expect(apiMocks.updateFolderMindmap).toHaveBeenCalledTimes(1)
  })

  it('supports inline Mermaid editing and saves via updateFolderMindmap', async () => {
    apiMocks.getFolderMindmap.mockResolvedValue(sampleFolderMindmap())
    const editedSource = 'mindmap\n  root((高等数学精要))\n    极限\n    微积分'
    apiMocks.updateFolderMindmap.mockResolvedValue(
      sampleFolderMindmap({
        mindmap_source: editedSource,
        is_custom_edited: true,
      }),
    )

    await renderView()

    const editBtn = findButton('编辑导图')
    expect(editBtn).toBeTruthy()
    await act(async () => {
      editBtn!.click()
    })

    const codeTab = findButton('源码编辑')
    expect(codeTab).toBeTruthy()
    await act(async () => {
      codeTab!.click()
    })

    const textarea = host.querySelector<HTMLTextAreaElement>(
      'textarea[aria-label="编辑文件夹思维导图源码"]',
    )
    expect(textarea).toBeTruthy()

    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set
    await act(async () => {
      setter?.call(textarea, editedSource)
      textarea!.dispatchEvent(new Event('input', { bubbles: true }))
    })

    const saveBtn = findButton('保存导图')
    expect(saveBtn).toBeTruthy()
    await act(async () => {
      saveBtn!.click()
    })
    await act(async () => {
      await new Promise(r => setTimeout(r, 20))
    })

    expect(apiMocks.updateFolderMindmap).toHaveBeenCalledWith({
      folder_path: '高等数学',
      mindmap_source: editedSource,
      expected_updated_at: 'v1:folder-snapshot',
    })
    expect(host.textContent).toContain('已手动编辑')
  })

  it('supports refreshing merged mindmap and exporting to note', async () => {
    apiMocks.getFolderMindmap.mockResolvedValue(sampleFolderMindmap({ is_custom_edited: true }))
    apiMocks.updateFolderMindmap.mockResolvedValue(sampleFolderMindmap({ is_custom_edited: false }))
    apiMocks.exportFolderMindmapToNote.mockResolvedValue({
      ok: true,
      note_id: 55,
      title: '高等数学 · 文件夹思维导图',
      route: '/notes',
    })

    await renderView()

    const refreshBtn = findButton('刷新合并')
    expect(refreshBtn).toBeTruthy()
    await act(async () => {
      refreshBtn!.click()
    })
    expect(apiMocks.updateFolderMindmap).not.toHaveBeenCalled()
    await act(async () => { findButton('取消', document.body)!.click() })
    expect(apiMocks.updateFolderMindmap).not.toHaveBeenCalled()
    await act(async () => { refreshBtn!.click() })
    await act(async () => { findButton('替换并合并', document.body)!.click() })
    await act(async () => {
      await new Promise(r => setTimeout(r, 20))
    })
    expect(apiMocks.updateFolderMindmap).toHaveBeenCalledWith({
      folder_path: '高等数学',
      reset_to_merged: true,
      expected_updated_at: 'v1:folder-snapshot',
    })

    const exportBtn = findButton('导出到笔记')
    expect(exportBtn).toBeTruthy()
    await act(async () => {
      exportBtn!.click()
    })
    await act(async () => {
      await new Promise(r => setTimeout(r, 20))
    })
    expect(apiMocks.exportFolderMindmapToNote).toHaveBeenCalledWith('高等数学')
  })

  it('renders multi-book synthesis badge, difficulty profiles, routing map, and perspectives inside Router', async () => {
    apiMocks.getFolderMindmap.mockResolvedValue(sampleFolderMindmap())
    apiMocks.getFolderDistillation.mockResolvedValue({
      folder_path: '高等数学',
      ready: true,
      folder: {
        id: 78,
        folder_path: '高等数学',
        status: 'auto_verified',
        summary_index: '按基础到拔高的三书互补微积分骨架。',
        payload: {},
        updated_at: '2026-12-31T02:00:00Z',
      },
      folder_synthesis: {
        collection_mode: 'parallel_multi_source',
        source_profiles: [
          { material_id: 101, title: '微积分教材', difficulty_tier: 'foundation', strengths: ['直觉好'] },
          { material_id: 102, title: '课堂笔记', difficulty_tier: 'intermediate', strengths: ['提炼快'] },
          { material_id: 103, title: '进阶习题集', difficulty_tier: 'advanced', strengths: ['证明深'] },
        ],
        topic_routing_map: [
          {
            topic: '极限与连续',
            recommended_sources: [
              { material_id: 101, title: '微积分教材', difficulty_tier: 'foundation', best_for: '入门' },
            ],
          },
          {
            topic: '泰勒展开',
            recommended_sources: [
              { material_id: 102, title: '课堂笔记', difficulty_tier: 'intermediate', best_for: '速查' },
            ],
          },
        ],
        perspectives_and_tensions: [
          {
            topic: '级数收敛判别顺序',
            viewpoints: [
              { material_id: 101, title: '微积分教材', angle: '按比值/根值法先判绝对收敛' },
            ],
            synthesis: '先看通项趋零，再结合绝对/条件收敛分层判别。',
          },
        ],
      },
      progress: {
        status: 'completed',
        percent: 100,
        total_materials: 3,
        distilled_materials: 3,
        running_count: 0,
        queued_count: 0,
        folder_synthesis_status: 'ready',
        label: '文件夹跨篇蒸馏完成（3/3 份资料）',
        detail: '跨篇合集骨架已合成',
        can_trigger: false,
        is_active: false,
      },
      materials: [],
    })

    await renderView()
    await act(async () => {
      await new Promise(r => setTimeout(r, 30))
    })

    expect(host.textContent).toContain('多书互补合集')
    const toggleBtn = findButton('查看跨篇心智模型')
    expect(toggleBtn).toBeTruthy()
    await act(async () => {
      toggleBtn!.click()
    })

    expect(host.textContent).toContain('各资料难度与擅长画像（3）')
    expect(host.textContent).toContain('按知识点跨书择优路由（2）')
    expect(host.textContent).toContain('多书视角与口径对照（1）')

    const jumpBtn = findButton('微积分教材')
    expect(jumpBtn).toBeTruthy()
    await act(async () => {
      jumpBtn!.click()
    })
  })
})
