import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it } from 'vitest'
import { useLocaleStore } from '../i18n'
import { Wordmark } from './brand'

afterEach(() => {
  useLocaleStore.getState().setLocale('zh-CN')
})

it('shows 启问 in Chinese, Maieutor in English, and both in login lockup', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(<Wordmark variant="lockup" />))
    expect(host.textContent).toBe('启问Maieutor')
    await act(async () => useLocaleStore.getState().setLocale('en-US'))
    expect(host.textContent).toBe('Maieutor启问')
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})
