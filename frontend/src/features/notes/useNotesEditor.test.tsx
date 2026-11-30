import 'fake-indexeddb/auto'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import ToastUIEditor from '@toast-ui/editor'
import { closeStudyDatabase, db, openStudyDatabase } from '../../db/studyDb'
import { toast } from '../../ui/toast'
import { useNotesEditor } from './useNotesEditor'
import { MarkdownLiveEditor } from '../../ui/MarkdownLiveEditor'

vi.mock('../../sync/SyncEngine', () => ({
  syncEngine: { syncAll: vi.fn() },
}))

let root: Root
let host: HTMLDivElement

beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  if (typeof Range !== 'undefined' && !Range.prototype.getClientRects) {
    Range.prototype.getClientRects = () => ({ length: 0, item: () => null, [Symbol.iterator]: function* () {} }) as unknown as DOMRectList
    Range.prototype.getBoundingClientRect = () => new DOMRect(0, 0, 0, 0)
  }
  localStorage.clear()
  await openStudyDatabase({ id: 901, created_at: '2026-11-01T00:00:00Z' })
  await db.notes.clear()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  vi.useRealTimers()
  act(() => root?.unmount())
  host?.remove()
  await db.notes.clear()
  await closeStudyDatabase()
  vi.unstubAllGlobals()
})

it('keeps equal-timestamp notes in a stable order across renders and settles local draft autosave without looping', async () => {
  const sameTs = '2026-11-27T02:35:12.580801Z'
  await db.notes.bulkPut([
    { _localId: 'n-100', _serverId: 100, _syncStatus: 'synced', _updatedAt: sameTs, _lastSyncedAt: sameTs, _conflictAt: null, _conflictServerData: null, title: '大模型推理', content: '原文A', note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: sameTs },
    { _localId: 'n-108', _serverId: 108, _syncStatus: 'synced', _updatedAt: sameTs, _lastSyncedAt: sameTs, _conflictAt: null, _conflictServerData: null, title: '神经元电生理', content: '原文B', note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: sameTs },
    { _localId: 'n-112', _serverId: 112, _syncStatus: 'synced', _updatedAt: sameTs, _lastSyncedAt: sameTs, _conflictAt: null, _conflictServerData: null, title: '注意资源', content: '原文C', note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: sameTs },
    { _localId: 'n-104', _serverId: 104, _syncStatus: 'synced', _updatedAt: sameTs, _lastSyncedAt: sameTs, _conflictAt: null, _conflictServerData: null, title: '货币时间价值', content: '原文D', note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: sameTs },
  ])

  let latest!: ReturnType<typeof useNotesEditor>
  const orderHistory: string[][] = []
  function Harness({ tick }: { tick: number }) {
    const ed = useNotesEditor()
    latest = ed
    if (ed.visible.length > 0) orderHistory.push(ed.visible.map(n => n._localId))
    return <div data-tick={tick} data-status={ed.status}>{ed.visible.map(n => n.title).join(',')}</div>
  }

  await act(async () => root.render(<Harness tick={0} />))
  await act(async () => { await new Promise(r => setTimeout(r, 30)) })

  // Deterministic order by _serverId DESC when _updatedAt ties
  const initialOrder = orderHistory[orderHistory.length - 1]
  expect(initialOrder).toEqual(['n-112', 'n-108', 'n-104', 'n-100'])

  // Force multiple re-renders: order must NEVER flip
  await act(async () => root.render(<Harness tick={1} />))
  await act(async () => root.render(<Harness tick={2} />))
  await act(async () => root.render(<Harness tick={3} />))
  for (const snapshot of orderHistory) {
    expect(snapshot).toEqual(initialOrder)
  }

  // Edit active note -> becomes dirty -> settles into 'saved' after 700ms and stays 'saved' without cycling back to 'dirty'
  vi.useFakeTimers()
  await act(async () => {
    latest.setContent('修改后的内容')
  })
  expect(latest.status).toBe('dirty')

  await act(async () => {
    await vi.advanceTimersByTimeAsync(750)
  })
  expect(latest.status).toBe('saved')

  // Re-render again and advance timers: status must stay 'saved' (never bounce back to 'dirty')
  await act(async () => root.render(<Harness tick={4} />))
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000)
  })
  expect(latest.status).toBe('saved')
  expect(orderHistory[orderHistory.length - 1]).toEqual(initialOrder)
})

it('does not falsely fire onChange when MarkdownLiveEditor loads bullet + bold + heading note content', async () => {
  const sample = [
    '### 核心直觉',
    '',
    '- **Transformer注意力机制**：自注意力计算与位置编码基础',
    '- **Token预算与上下文窗口**：长上下文衰减与窗口配额管理',
    '',
    '### 易错卡点与自测',
    '合上笔记后，尝试用不带术语的大白话解释「Transformer注意力机制」。',
  ].join('\n')

  const onChange = vi.fn()
  await act(async () => {
    root.render(<MarkdownLiveEditor value={sample} onChange={onChange} />)
  })
  await act(async () => {
    root.render(<MarkdownLiveEditor value={sample} onChange={onChange} />)
  })
  expect(onChange).not.toHaveBeenCalled()
})

it('flushes pending debounced draft before switching notes, on beforeunload, and on unmount', async () => {
  const ts = '2026-11-27T02:35:12.580801Z'
  await db.notes.bulkPut([
    { _localId: 'n-a', _serverId: 2, _syncStatus: 'synced', _updatedAt: ts, _lastSyncedAt: ts, _conflictAt: null, _conflictServerData: null, title: '笔记 A', content: '原始 A', note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: ts },
    { _localId: 'n-b', _serverId: 1, _syncStatus: 'synced', _updatedAt: ts, _lastSyncedAt: ts, _conflictAt: null, _conflictServerData: null, title: '笔记 B', content: '原始 B', note_type: 'general', material_id: null, chapter_id: null, tags: '[]', links: '[]', created_at: ts },
  ])

  let latest!: ReturnType<typeof useNotesEditor>
  function Harness() {
    latest = useNotesEditor()
    return <div>{latest.active?._localId}:{latest.content}</div>
  }

  await act(async () => root.render(<Harness />))
  await act(async () => { await new Promise(r => setTimeout(r, 30)) })
  expect(latest.active?._localId).toBe('n-a')

  vi.useFakeTimers()
  // Type within the 700ms debounce window and immediately switch to Note B.
  await act(async () => {
    latest.setContent('切笔记前最后200ms输入')
  })
  expect(latest.status).toBe('dirty')
  expect(localStorage.getItem('mnemox_note_draft:n-a')).toBeNull()

  const noteB = latest.notes.find(n => n._localId === 'n-b')!
  const noteA = latest.notes.find(n => n._localId === 'n-a')!
  await act(async () => {
    latest.open(noteB)
  })
  const savedAfterSwitch = JSON.parse(localStorage.getItem('mnemox_note_draft:n-a') || 'null')
  expect(savedAfterSwitch?.content).toBe('切笔记前最后200ms输入')

  // Switching back to Note A restores the flushed draft.
  await act(async () => {
    latest.open(noteA)
  })
  expect(latest.status).toBe('restored')
  expect(latest.content).toBe('切笔记前最后200ms输入')

  // beforeunload flushes immediately within 700ms.
  await act(async () => {
    latest.setContent('关闭标签页前输入')
  })
  act(() => {
    window.dispatchEvent(new Event('beforeunload'))
  })
  expect(JSON.parse(localStorage.getItem('mnemox_note_draft:n-a') || 'null')?.content).toBe('关闭标签页前输入')

  // Unmount flushes immediately within 700ms.
  await act(async () => {
    latest.setContent('切路由卸载前输入')
  })
  act(() => root.unmount())
  expect(JSON.parse(localStorage.getItem('mnemox_note_draft:n-a') || 'null')?.content).toBe('切路由卸载前输入')
})

it('clears conflicting filters and keeps newly created/imported notes active while useLiveQuery catches up', async () => {
  const ts = '2026-11-27T02:35:12.580801Z'
  await db.notes.bulkPut([
    { _localId: 'n-existing', _serverId: 10, _syncStatus: 'synced', _updatedAt: ts, _lastSyncedAt: ts, _conflictAt: null, _conflictServerData: null, title: '旧笔记', content: '旧内容', note_type: 'general', material_id: null, chapter_id: null, tags: '["数学"]', links: '[]', created_at: ts },
  ])

  let latest!: ReturnType<typeof useNotesEditor>
  function Harness() {
    latest = useNotesEditor()
    return <div>{latest.active?._localId}</div>
  }

  await act(async () => root.render(<Harness />))
  await act(async () => { await new Promise(r => setTimeout(r, 30)) })

  // Apply conflicting search query and pending folder filter.
  await act(async () => {
    latest.setQuery('不存在的搜索词')
    latest.setFolder('pending')
  })
  expect(latest.visible).toHaveLength(0)

  let createdId = ''
  await act(async () => {
    const created = await latest.create()
    createdId = created._localId
  })
  // Immediately active even before Dexie live query emits, with conflicting filters cleared.
  expect(latest.query).toBe('')
  expect(latest.folder).toBe('all')
  expect(latest.active?._localId).toBe(createdId)

  await act(async () => { await new Promise(r => setTimeout(r, 40)) })
  expect(latest.active?._localId).toBe(createdId)
  expect(latest.visible.some(n => n._localId === createdId)).toBe(true)

  // Importing while filtered by a tag clears the conflicting tag filter and keeps the imported note active.
  await act(async () => {
    latest.setFolder('tag:数学')
    latest.setQuery('数学')
  })
  let importedId = ''
  await act(async () => {
    const imported = await latest.createNote({ title: '导入笔记', content: '来自 Obsidian', note_type: 'general', tags: [] })
    importedId = imported._localId
    latest.openCreated(imported)
  })
  expect(latest.query).toBe('')
  expect(latest.folder).toBe('all')
  expect(latest.active?._localId).toBe(importedId)

  await act(async () => { await new Promise(r => setTimeout(r, 40)) })
  expect(latest.active?._localId).toBe(importedId)
})

it('shows uploading placeholder, replaces on success, reverts + toasts on failure, and ignores post-unmount resolution', async () => {
  let capturedHook: ((blob: Blob | File, cb: (url: string, alt?: string) => void) => void) | null = null
  const origAddHook = ToastUIEditor.prototype.addHook
  const addHookSpy = vi.spyOn(ToastUIEditor.prototype, 'addHook').mockImplementation(function (this: any, ...args: unknown[]) {
    const [type, handler] = args
    if (type === 'addImageBlobHook') capturedHook = handler as typeof capturedHook
    return origAddHook.apply(this, args as [string, any])
  })
  const toastErrSpy = vi.spyOn(toast, 'error').mockImplementation(() => '')

  try {
    let resolveUpload!: (v: { url: string; markdown: string; alt: string } | null) => void
    const onUploadImage = vi.fn(() => new Promise<{ url: string; markdown: string; alt: string } | null>(r => { resolveUpload = r }))
    const onChange = vi.fn()

    await act(async () => {
      root.render(<MarkdownLiveEditor value="笔记开头" onChange={onChange} onUploadImage={onUploadImage} />)
    })
    expect(capturedHook).toBeTypeOf('function')

    // 1. Success flow: placeholder appears while pending, then replaced by real markdown + onChange notified.
    const file = new File(['abc'], 'diagram.png', { type: 'image/png' })
    act(() => {
      capturedHook!(file, vi.fn())
    })
    expect(host.textContent).toContain('上传中…')

    await act(async () => {
      resolveUpload({ url: '/api/images/1.png', markdown: '![diagram](/api/images/1.png)', alt: 'diagram' })
      await Promise.resolve()
    })
    expect(host.textContent).not.toContain('上传中…')
    expect(onChange).toHaveBeenCalled()
    expect(onChange.mock.calls[onChange.mock.calls.length - 1][0]).toContain('![diagram](/api/images/1.png)')

    // 2. Failure flow: placeholder is reverted and toast.error is shown.
    onChange.mockClear()
    const failUpload = vi.fn().mockResolvedValue(null)
    await act(async () => {
      root.render(<MarkdownLiveEditor value="纯文本" onChange={onChange} onUploadImage={failUpload} />)
    })
    await act(async () => {
      capturedHook!(file, vi.fn())
      await Promise.resolve()
    })
    expect(host.textContent).not.toContain('上传中…')
    expect(toastErrSpy).toHaveBeenCalledWith('图片上传失败')

    // 3. Unmount race: resolving after unmount must not throw or fire onChange.
    onChange.mockClear()
    let resolveLate!: (v: { url: string; markdown: string; alt: string } | null) => void
    const slowUpload = vi.fn(() => new Promise<{ url: string; markdown: string; alt: string } | null>(r => { resolveLate = r }))
    await act(async () => {
      root.render(<MarkdownLiveEditor value="切换前" onChange={onChange} onUploadImage={slowUpload} />)
    })
    act(() => {
      capturedHook!(file, vi.fn())
    })
    act(() => root.unmount())
    await act(async () => {
      resolveLate({ url: '/api/images/late.png', markdown: '![late](/api/images/late.png)', alt: 'late' })
      await Promise.resolve()
    })
    expect(onChange).not.toHaveBeenCalled()
  } finally {
    addHookSpy.mockRestore()
    toastErrSpy.mockRestore()
  }
})
