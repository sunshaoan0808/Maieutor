import { useCallback, useEffect, useRef, useState } from 'react'
import { splitSentences, type SpeechSentence } from './speechSentences'

export interface SpeechControls {
  supported: boolean
  /** 浏览器有语音引擎但可能一个 voice 都没有（无头/精简系统），这种环境不要留朗读按钮。 */
  voiceAvailable: boolean
  speaking: boolean
  speak: (text: string) => void
  speakFrom: (text: string, sentenceIndex: number) => void
  stop: () => void
  currentSentence: string
  currentIndex: number
}

const MAX_SPEECH_LENGTH = 8000
/** Fallback reading speed when the browser reports no boundary charIndex. */
const CHARS_PER_MINUTE = 200

function pickVoice(voices: SpeechSynthesisVoice[], lang: string): SpeechSynthesisVoice | undefined {
  const normalized = lang.toLowerCase()
  const prefix = normalized.split('-')[0]
  return voices.find(voice => voice.lang.toLowerCase() === normalized)
    ?? voices.find(voice => voice.lang.toLowerCase().startsWith(`${prefix}-`))
    ?? voices.find(voice => voice.lang.toLowerCase() === prefix)
}

/** Binary-search the sentence whose [start, end) range contains charIndex. */
function findSentenceAt(sentences: SpeechSentence[], charIndex: number): number {
  if (!sentences.length) return -1
  let low = 0
  let high = sentences.length - 1
  let found = 0
  while (low <= high) {
    const mid = (low + high) >> 1
    if (sentences[mid].start <= charIndex) {
      found = mid
      low = mid + 1
    } else {
      high = mid - 1
    }
  }
  return found
}

/** 零依赖的浏览器朗读封装：统一管理当前 utterance，卸载时自动停止。 */
export function useSpeech(lang?: string): SpeechControls {
  const supported = typeof window !== 'undefined'
    && typeof window.speechSynthesis !== 'undefined'
    && typeof window.SpeechSynthesisUtterance !== 'undefined'
  const [speaking, setSpeaking] = useState(false)
  const [currentSentence, setCurrentSentence] = useState('')
  const [currentIndex, setCurrentIndex] = useState(-1)
  const utteranceRef = useRef<SpeechSynthesisUtterance | null>(null)
  const startedAtRef = useRef(0)

  const clearCurrent = useCallback(() => {
    setCurrentSentence('')
    setCurrentIndex(-1)
  }, [])

  const [voiceCount, setVoiceCount] = useState(0)
  useEffect(() => {
    if (!supported) return
    const synth = window.speechSynthesis
    const sync = () => setVoiceCount(synth.getVoices().length)
    sync()
    // Chrome 首帧常返回空列表，voiceschanged 之后才可用。
    synth.addEventListener?.('voiceschanged', sync)
    return () => synth.removeEventListener?.('voiceschanged', sync)
  }, [supported])

  const stop = useCallback(() => {
    if (!supported) return
    try {
      window.speechSynthesis.cancel()
    } catch {
      // 某些 WebView 在页面切走时会拒绝 cancel，忽略即可。
    }
    utteranceRef.current = null
    setSpeaking(false)
    clearCurrent()
  }, [supported, clearCurrent])

  const begin = useCallback((text: string, startSentence: number) => {
    if (!supported) return
    const content = text.slice(0, MAX_SPEECH_LENGTH)
    if (!content.trim()) return
    const sentences = splitSentences(content)
    if (!sentences.length) return
    const requested = Number.isFinite(startSentence) ? Math.floor(startSentence) : 0
    const startIndex = Math.min(Math.max(0, requested), sentences.length - 1)
    const from = sentences[startIndex].start
    const utteranceText = content.slice(from)
    if (!utteranceText.trim()) return

    const synth = window.speechSynthesis
    // 先取消上一段，避免连点时排队整篇朗读。
    try {
      synth.cancel()
    } catch {
      // 同上：停止失败不阻断新的朗读。
    }
    const utterance = new SpeechSynthesisUtterance(utteranceText)
    const targetLang = lang || document.documentElement.lang || 'zh-CN'
    utterance.lang = targetLang
    utterance.rate = 1
    utterance.pitch = 1
    const voice = pickVoice(synth.getVoices(), targetLang)
    if (voice) utterance.voice = voice

    const applyCharIndex = (charIndex: number) => {
      const absolute = from + Math.max(0, charIndex)
      const found = findSentenceAt(sentences, absolute)
      if (found < 0) return
      const sentence = sentences[found]
      setCurrentSentence(previous => (previous === sentence.text ? previous : sentence.text))
      setCurrentIndex(previous => (previous === found ? previous : found))
    }

    utterance.onboundary = event => {
      if (typeof event.charIndex === 'number' && event.charIndex >= 0) {
        applyCharIndex(event.charIndex)
        return
      }
      // Some engines fire boundary events without a usable charIndex; estimate
      // the position from elapsed time at a conservative 200 characters/minute.
      if (event.name === 'word') {
        const elapsed = Date.now() - startedAtRef.current
        const estimated = Math.min(utteranceText.length, Math.floor((elapsed / 60_000) * CHARS_PER_MINUTE))
        applyCharIndex(estimated)
      }
    }

    const finish = () => {
      if (utteranceRef.current !== utterance) return
      utteranceRef.current = null
      setSpeaking(false)
      clearCurrent()
    }
    utterance.onend = finish
    utterance.onerror = finish

    utteranceRef.current = utterance
    startedAtRef.current = Date.now()
    setCurrentSentence(sentences[startIndex].text)
    setCurrentIndex(startIndex)
    setSpeaking(true)
    synth.speak(utterance)
  }, [supported, lang, clearCurrent])

  const speak = useCallback((text: string) => {
    begin(text, 0)
  }, [begin])

  const speakFrom = useCallback((text: string, sentenceIndex: number) => {
    begin(text, sentenceIndex)
  }, [begin])

  useEffect(() => () => {
    if (!supported) return
    try {
      window.speechSynthesis.cancel()
    } catch {
      // 卸载阶段的 cancel 失败无需上报。
    }
    utteranceRef.current = null
    setCurrentSentence('')
    setCurrentIndex(-1)
  }, [supported])

  return { supported, voiceAvailable: supported && voiceCount > 0, speaking, speak, speakFrom, stop, currentSentence, currentIndex }
}
