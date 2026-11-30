import { act, createRef } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MarkdownLiveEditor, type MarkdownLiveEditorHandle } from './MarkdownLiveEditor'
import { toEditorMarkdown, fromEditorMarkdown } from '../lib/editorTaskMarkers'

let root: Root
let host: HTMLDivElement
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
})
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals() })
it('round-trips task metadata through the real WYSIWYG editor without exposing it or crashing', async () => {
  const ref = createRef<MarkdownLiveEditorHandle>()
  const change = vi.fn()
  await act(async () => root.render(<MarkdownLiveEditor ref={ref} value="- [ ] 关联任务 <!-- task:42:v3 -->" onChange={change} />))
  expect(ref.current?.getMarkdown()).toContain('<!-- task:42:v3 -->')
  expect(ref.current?.getMarkdown()).not.toContain('widget0')
  expect(host.querySelector('.toastui-editor-ww-container')?.textContent).not.toContain('task:42')
  await act(async () => root.render(<MarkdownLiveEditor ref={ref} value="- [x] 已完成 <!-- task:42:v4 -->" onChange={change} />))
  expect(ref.current?.getMarkdown()).toContain('[x] 已完成 <!-- task:42:v4 -->')
  expect(change).not.toHaveBeenCalled()
  act(() => ref.current?.setMarkdown('- [ ] 新标题 <!-- task:42:v4 --> 补充说明'))
  expect(ref.current?.getMarkdown()).toContain('<!-- task:42:v4 --> 补充说明')
})
it('leaves fenced and inline examples literal while preserving task identities and versions', () => {
  const markdown = '- [ ] 标题 <!-- task:1:v3 -->\n- [ ] 示例 `<!-- task:2:v1 -->`\n```md\n- [ ] 代码 <!-- task:3:v1 -->\n```'
  const encoded = toEditorMarkdown(markdown)
  expect(encoded).toContain('$$widget0 mnemox-task:1:v3$$')
  expect(encoded).toContain('`<!-- task:2:v1 -->`')
  expect(encoded).toContain('- [ ] 代码 <!-- task:3:v1 -->')
  expect(fromEditorMarkdown(encoded)).toBe(markdown)
})
it('does not globally import github-dark highlight.js styles and defines theme-aware checkbox/code CSS', async () => {
  const fsModule = 'node:fs'
  const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
    readFileSync(path: string, encoding: 'utf8'): string
  }
  const tsx = readFileSync('src/ui/MarkdownLiveEditor.tsx', 'utf8')
  const css = readFileSync('src/ui/markdownEditor.css', 'utf8')
  expect(tsx).not.toContain('highlight.js/styles/github-dark.css')
  expect(css).toContain(":root[data-mx-theme='dark'] .mx-md .toastui-editor-contents .task-list-item.checked::before")
  expect(css).toContain('background-color: var(--mx-success)')
  expect(css).toContain('color: var(--mx-text)')
})
