import { createElement } from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useSpeech, type SpeechControls } from './useSpeech'

let host: HTMLDivElement
let root: Root
let controls: SpeechControls | null = null

function Harness() {
  controls = useSpeech()
  return null
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  controls = null
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

async function mount() {
  await act(async () => root.render(createElement(Harness)))
  return controls!
}

describe('useSpeech', () => {
  it('reports unsupported when speechSynthesis is unavailable', async () => {
    vi.stubGlobal('speechSynthesis', undefined)
    vi.stubGlobal('SpeechSynthesisUtterance', undefined)
    const speech = await mount()
    expect(speech.supported).toBe(false)
    act(() => speech.speak('你好'))
    expect(speech.speaking).toBe(false)
  })

  it('cancels the previous utterance, speaks, and stops on demand', async () => {
    const cancel = vi.fn()
    const speak = vi.fn()
    vi.stubGlobal('speechSynthesis', {
      cancel,
      speak,
      getVoices: () => [
        { lang: 'en-US', name: 'English' },
        { lang: 'zh-CN', name: '中文' },
      ],
    })
    class FakeUtterance {
      text: string
      lang = ''
      rate = 1
      pitch = 1
      voice: unknown = null
      onend: (() => void) | null = null
      onerror: (() => void) | null = null
      onboundary: ((event: { charIndex?: number; name?: string }) => void) | null = null
      constructor(text: string) { this.text = text }
    }
    vi.stubGlobal('SpeechSynthesisUtterance', FakeUtterance)

    const speech = await mount()
    expect(speech.supported).toBe(true)

    act(() => speech.speak('请朗读这一段。'))
    expect(cancel).toHaveBeenCalled()
    expect(speak).toHaveBeenCalledTimes(1)
    const utterance = speak.mock.calls[0][0] as FakeUtterance
    expect(utterance.text).toBe('请朗读这一段。')
    expect(utterance.rate).toBe(1)
    expect(utterance.pitch).toBe(1)
    expect((utterance.voice as { lang?: string } | null)?.lang).toBe('zh-CN')
    expect(controls!.speaking).toBe(true)

    act(() => speech.stop())
    expect(cancel).toHaveBeenCalledTimes(2)
    expect(controls!.speaking).toBe(false)
  })

  it('tracks the current sentence from a boundary event and clears it on stop', async () => {
    const cancel = vi.fn()
    const speak = vi.fn()
    vi.stubGlobal('speechSynthesis', {
      cancel,
      speak,
      getVoices: () => [],
    })
    class FakeUtterance {
      text: string
      lang = ''
      rate = 1
      pitch = 1
      voice: unknown = null
      onend: (() => void) | null = null
      onerror: (() => void) | null = null
      onboundary: ((event: { charIndex?: number; name?: string }) => void) | null = null
      constructor(text: string) { this.text = text }
    }
    vi.stubGlobal('SpeechSynthesisUtterance', FakeUtterance)

    const speech = await mount()
    act(() => speech.speak('第一句。第二句。第三句。'))
    const utterance = speak.mock.calls[0][0] as FakeUtterance
    expect(controls!.currentSentence).toBe('第一句。')
    expect(controls!.currentIndex).toBe(0)

    act(() => utterance.onboundary?.({ charIndex: 5, name: 'word' }))
    expect(controls!.currentSentence).toBe('第二句。')
    expect(controls!.currentIndex).toBe(1)

    act(() => speech.stop())
    expect(controls!.currentSentence).toBe('')
    expect(controls!.currentIndex).toBe(-1)
  })

  it('can start reading from a later sentence and keeps original indices', async () => {
    const cancel = vi.fn()
    const speak = vi.fn()
    vi.stubGlobal('speechSynthesis', {
      cancel,
      speak,
      getVoices: () => [],
    })
    class FakeUtterance {
      text: string
      lang = ''
      rate = 1
      pitch = 1
      voice: unknown = null
      onend: (() => void) | null = null
      onerror: (() => void) | null = null
      onboundary: ((event: { charIndex?: number; name?: string }) => void) | null = null
      constructor(text: string) { this.text = text }
    }
    vi.stubGlobal('SpeechSynthesisUtterance', FakeUtterance)

    const speech = await mount()
    act(() => speech.speakFrom('第一句。第二句。第三句。', 1))
    const utterance = speak.mock.calls[0][0] as FakeUtterance
    expect(utterance.text).toBe('第二句。第三句。')
    expect(controls!.currentSentence).toBe('第二句。')
    expect(controls!.currentIndex).toBe(1)

    act(() => utterance.onboundary?.({ charIndex: 5, name: 'word' }))
    expect(controls!.currentSentence).toBe('第三句。')
    expect(controls!.currentIndex).toBe(2)

    act(() => utterance.onend?.())
    expect(controls!.currentSentence).toBe('')
    expect(controls!.currentIndex).toBe(-1)
    expect(controls!.speaking).toBe(false)
  })
})
