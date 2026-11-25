import { describe, expect, it } from 'vitest'
import { formatUploadTitle, isIgnoredPath } from './folderDrop'

describe('folderDrop helpers', () => {
  it('filters hidden files and macOS metadata paths', () => {
    expect(isIgnoredPath('__MACOSX/course/._note.md')).toBe(true)
    expect(isIgnoredPath('.DS_Store')).toBe(true)
    expect(isIgnoredPath('week1/.hidden.md')).toBe(true)
    expect(isIgnoredPath('week1/attention.pdf')).toBe(false)
  })

  it('preserves immediate parent folder in display title for nested files', () => {
    const f = new File(['hello'], 'ch1.md', { type: 'text/markdown' })
    expect(formatUploadTitle(f, 'ch1.md')).toBe('ch1.md')
    expect(formatUploadTitle(f, 'ml-notes/week1/ch1.md')).toBe('week1 / ch1.md')
  })
})
