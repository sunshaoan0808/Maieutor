import { describe, expect, it } from 'vitest'
import { MAX_SPEECH_SENTENCES, splitSentences } from './speechSentences'

describe('splitSentences', () => {
  it('splits Chinese text on sentence-ending punctuation', () => {
    const text = '第一句。第二句！第三句？'
    expect(splitSentences(text).map(item => item.text)).toEqual([
      '第一句。',
      '第二句！',
      '第三句？',
    ])
  })

  it('splits English text and keeps punctuation runs together', () => {
    const text = 'Hello world! How are you? I am fine.'
    expect(splitSentences(text).map(item => item.text)).toEqual([
      'Hello world!',
      'How are you?',
      'I am fine.',
    ])
    expect(splitSentences('What?! Really.').map(item => item.text)).toEqual(['What?!', 'Really.'])
  })

  it('treats newlines as sentence boundaries', () => {
    expect(splitSentences('第一行\n第二行\n\n第三行').map(item => item.text)).toEqual([
      '第一行',
      '第二行',
      '第三行',
    ])
  })

  it('reports offsets into the original string, excluding surrounding whitespace', () => {
    const text = '  第一句。  第二句。  '
    const sentences = splitSentences(text)
    expect(sentences.map(item => item.text)).toEqual(['第一句。', '第二句。'])
    expect(sentences[0]).toMatchObject({ start: 2, end: 6 })
    expect(sentences[1]).toMatchObject({ start: 8, end: 12 })
    for (const sentence of sentences) {
      expect(text.slice(sentence.start, sentence.end)).toBe(sentence.text)
    }
  })

  it('returns nothing for empty or punctuation-only input', () => {
    expect(splitSentences('')).toEqual([])
    expect(splitSentences('   \n\n  ')).toEqual([])
    expect(splitSentences('。。。！！！\n？！')).toEqual([])
  })

  it('drops punctuation-only fragments between real sentences', () => {
    expect(splitSentences('第一句。 。。。 第二句').map(item => item.text)).toEqual(['第一句。', '第二句'])
  })

  it('caps very long documents at the sentence limit', () => {
    const sentences = splitSentences('句子。'.repeat(MAX_SPEECH_SENTENCES + 100))
    expect(sentences).toHaveLength(MAX_SPEECH_SENTENCES)
    expect(sentences[sentences.length - 1].text).toBe('句子。')
  })
})
