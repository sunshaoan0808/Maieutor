import { describe, expect, it } from 'vitest'
import {
  buildFolderListing,
  buildMaterialTitle,
  formatUploadTitle,
  isIgnoredPath,
  parseMaterialPath,
} from './folderDrop'

describe('folderDrop helpers', () => {
  it('filters hidden files and macOS metadata paths', () => {
    expect(isIgnoredPath('__MACOSX/course/._note.md')).toBe(true)
    expect(isIgnoredPath('.DS_Store')).toBe(true)
    expect(isIgnoredPath('week1/.hidden.md')).toBe(true)
    expect(isIgnoredPath('week1/attention.pdf')).toBe(false)
  })

  it('preserves full nested folder hierarchy and optional base folder on upload', () => {
    const f = new File(['hello'], 'ch1.md', { type: 'text/markdown' })
    expect(formatUploadTitle(f, 'ch1.md')).toBe('ch1.md')
    expect(formatUploadTitle(f, 'ml-notes/week1/ch1.md')).toBe('ml-notes / week1 / ch1.md')
    expect(formatUploadTitle(f, 'nanoagent/agent.py', 'Agent 学习')).toBe('Agent 学习 / nanoagent / agent.py')
  })

  it('builds hierarchical folder listing with breadcrumbs, counts, and empty custom folders', () => {
    const materials = [
      { id: 1, title: '顶层笔记.md' },
      { id: 2, title: 'nanoagent / agent.py' },
      { id: 3, title: 'nanoagent / tools / search.py' },
      { id: 4, title: 'Agent 学习 / LangGraph.md' },
    ]
    const root = buildFolderListing(materials, '', ['待整理'])
    expect(root.files.map(m => m.id)).toEqual([1])
    expect(root.subfolders.map(f => [f.name, f.count, f.isCustom])).toEqual([
      ['待整理', 0, true],
      ['Agent 学习', 1, false],
      ['nanoagent', 2, false],
    ])

    const nano = buildFolderListing(materials, 'nanoagent', [])
    expect(nano.breadcrumbs.map(b => b.label)).toEqual(['全部资料', 'nanoagent'])
    expect(nano.files.map(m => m.id)).toEqual([2])
    expect(nano.subfolders.map(f => [f.name, f.path, f.count])).toEqual([['tools', 'nanoagent / tools', 1]])

    expect(parseMaterialPath('nanoagent / tools / search.py')).toEqual({
      folder: 'nanoagent / tools',
      name: 'search.py',
      segments: ['nanoagent', 'tools'],
    })
    expect(buildMaterialTitle('Agent 学习', 'search.py')).toBe('Agent 学习 / search.py')
  })
})
