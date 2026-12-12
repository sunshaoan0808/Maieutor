import { useCallback, useEffect, useRef, useState } from 'react'

export interface SpeechControls {
  supported: boolean
  speaking: boolean
  speak: (text: string) => void
  stop: () => void
}

const MAX_SPEECH_LENGTH = 8000

function pickVoice(voices: SpeechSynthesisVoice[], lang: string): SpeechSynthesisVoice | undefined {
  const normalized = lang.toLowerCase()
  const prefix = normalized.split('-')[0]
  return voices.find(voice => voice.lang.toLowerCase() === normalized)
    ?? voices.find(voice => voice.lang.toLowerCase().startsWith(`${prefix}-`))
    ?? voices.find(voice => voice.lang.toLowerCase() === prefix)
}

/** 零依赖的浏览器朗读封装：统一管理当前 utterance，卸载时自动停止。 */
export function useSpeech(lang?: string): SpeechControls {
  const supported = typeof window !== 'undefined'
    && typeof window.speechSynthesis !== 'undefined'
    && typeof window.SpeechSynthesisUtterance !== 'undefined'
  const [speaking, setSpeaking] = useState(false)
  const utteranceRef = useRef<SpeechSynthesisUtterance | null>(null)

  const stop = useCallback(() => {
    if (!supported) return
    try {
      window.speechSynthesis.cancel()
    } catch {
      // 某些 WebView 在页面切走时会拒绝 cancel，忽略即可。
    }
    utteranceRef.current = null
    setSpeaking(false)
  }, [supported])

  const speak = useCallback((text: string) => {
    if (!supported) return
    const content = text.replace(/\s+/g, ' ').trim().slice(0, MAX_SPEECH_LENGTH)
    if (!content) return
    const synth = window.speechSynthesis
    // 先取消上一段，避免连点时排队整篇朗读。
    try {
      synth.cancel()
    } catch {
      // 同上：停止失败不阻断新的朗读。
    }
    const utterance = new SpeechSynthesisUtterance(content)
    const targetLang = lang || document.documentElement.lang || 'zh-CN'
    utterance.lang = targetLang
    utterance.rate = 1
    utterance.pitch = 1
    const voice = pickVoice(synth.getVoices(), targetLang)
    if (voice) utterance.voice = voice
    utterance.onend = () => {
      if (utteranceRef.current === utterance) {
        utteranceRef.current = null
        setSpeaking(false)
      }
    }
    utterance.onerror = () => {
      if (utteranceRef.current === utterance) {
        utteranceRef.current = null
        setSpeaking(false)
      }
    }
    utteranceRef.current = utterance
    setSpeaking(true)
    synth.speak(utterance)
  }, [supported, lang])

  useEffect(() => () => {
    if (!supported) return
    try {
      window.speechSynthesis.cancel()
    } catch {
      // 卸载阶段的 cancel 失败无需上报。
    }
  }, [supported])

  return { supported, speaking, speak, stop }
}
