import { describe, expect, it } from 'vitest'
import { safeRedirectTarget } from './oauthApi'

describe('safeRedirectTarget', () => {
  it('keeps https return addresses, and http only for a local client', () => {
    const chatgpt = 'https://chatgpt.com/connector_platform_oauth_redirect?code=c&state=s'
    expect(safeRedirectTarget(chatgpt)).toBe(chatgpt)
    expect(safeRedirectTarget('http://127.0.0.1:3000/callback?code=c')).toBe('http://127.0.0.1:3000/callback?code=c')
  })

  it('refuses anything a browser could be tricked into running or opening', () => {
    for (const value of ['javascript:alert(1)', 'data:text/html,hi', 'http://evil.test/cb', '//evil.test/cb', 'not a url', '']) {
      expect(safeRedirectTarget(value)).toBeNull()
    }
  })
})
