import { describe, expect, it } from 'vitest'
import { mergeQuoteMetadata, type QuoteDraft } from './quoteMetadata'

const initial: QuoteDraft = {
  title: '对话摘录', content: '解释 Tool Calling 的原理',
  tags: ['对话摘录'], saving: false, metadataLoading: true,
  titleEdited: false, tagsEdited: false,
}

describe('AI quote metadata suggestions', () => {
  it('fills untouched note title and tag fields from the suggestion', () => {
    const result = mergeQuoteMetadata(initial, {
      title: '工具调用与函数执行', tags: [' Agent ', 'Tool Calling', '', 'Python'],
    })
    expect(result.title).toBe('工具调用与函数执行')
    expect(result.tags).toEqual(['Agent', 'Tool Calling', 'Python'])
    expect(result.metadataLoading).toBe(false)
  })
  it('does not overwrite either field after learner manually edited it', () => {
    const result = mergeQuoteMetadata({
      ...initial, title: '我改的标题', tags: ['自己选择的标签'],
      titleEdited: true, tagsEdited: true,
    }, { title: 'AI 覆盖标题', tags: ['AI 覆盖标签'] })
    expect(result.title).toBe('我改的标题')
    expect(result.tags).toEqual(['自己选择的标签'])
  })
  it('handles upstream failure and empty suggestions without deleting manual values', () => {
    expect(mergeQuoteMetadata(initial, null)).toEqual({ ...initial, metadataLoading: false })
    expect(mergeQuoteMetadata(initial, { title: '', tags: [] }).title).toBe(initial.title)
  })
})
