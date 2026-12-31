export interface SpeechSentence {
  text: string
  start: number
  end: number
}

/** Upper bound so a whole book cannot turn into one huge boundary index. */
export const MAX_SPEECH_SENTENCES = 400

const TERMINATOR_RE = /[。！？!?；;\n]/
const WHITESPACE_RE = /\s/
const NON_MEANINGFUL_RE = /[\s\p{P}\p{S}]/gu

/**
 * Split text into speakable sentences while keeping character offsets into the
 * original string. Offsets let `SpeechSynthesisUtterance` boundary events map
 * `charIndex` back onto the sentence currently being read.
 */
export function splitSentences(text: string): SpeechSentence[] {
  const sentences: SpeechSentence[] = []
  if (typeof text !== 'string' || !text || text.length === 0) return sentences

  const length = text.length
  let index = 0
  while (index < length && sentences.length < MAX_SPEECH_SENTENCES) {
    while (index < length && WHITESPACE_RE.test(text[index])) index += 1
    if (index >= length) break

    const start = index
    let cursor = index
    let end = length
    while (cursor < length) {
      if (TERMINATOR_RE.test(text[cursor])) {
        let terminatorEnd = cursor + 1
        while (terminatorEnd < length && TERMINATOR_RE.test(text[terminatorEnd])) terminatorEnd += 1
        end = terminatorEnd
        break
      }
      cursor += 1
    }

    // Trailing whitespace belongs to the gap between sentences, not the text.
    let textEnd = end
    while (textEnd > start && WHITESPACE_RE.test(text[textEnd - 1])) textEnd -= 1
    const sentenceText = text.slice(start, textEnd)
    if (sentenceText && sentenceText.replace(NON_MEANINGFUL_RE, '')) {
      sentences.push({ text: sentenceText, start, end: textEnd })
    }
    index = end
  }

  return sentences
}
