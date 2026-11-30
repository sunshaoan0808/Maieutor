const assert = require('node:assert/strict')
const path = require('node:path')
const test = require('node:test')
const { pathToFileURL } = require('node:url')

const {
  INTRO_SEEN_PREF_KEY,
  THEME_MODE_PREF_KEY,
  createSplashState,
  getSplashBackgroundColor,
  isFirstRunIntro,
  isTrustedSplashUrl,
  markIntroSeen,
  readSavedSplashThemeMode,
  resolveSplashTheme,
} = require('./desktopSplash')

test('resolveSplashTheme honors explicit preference and falls back to system theme', () => {
  assert.equal(resolveSplashTheme({ savedMode: 'dark', shouldUseDarkColors: false }), 'dark')
  assert.equal(resolveSplashTheme({ savedMode: 'warm', shouldUseDarkColors: true }), 'light')
  assert.equal(resolveSplashTheme({ savedMode: 'system', shouldUseDarkColors: true }), 'dark')
  assert.equal(resolveSplashTheme({ savedMode: 'system', shouldUseDarkColors: false }), 'light')
  assert.equal(resolveSplashTheme({ savedMode: null, shouldUseDarkColors: true }), 'dark')
  assert.equal(getSplashBackgroundColor('light'), '#F4F1EA')
  assert.equal(getSplashBackgroundColor('dark'), '#131210')
})

test('first-run intro flag persists through desktop preference store', () => {
  const map = new Map()
  const store = {
    get: (k) => (map.has(k) ? map.get(k) : null),
    set: (k, v) => { map.set(k, v); return v },
  }

  assert.equal(isFirstRunIntro(store), true)
  assert.equal(readSavedSplashThemeMode(store), null)

  markIntroSeen(store)
  assert.equal(map.get(INTRO_SEEN_PREF_KEY), true)
  assert.equal(isFirstRunIntro(store), false)

  store.set(THEME_MODE_PREF_KEY, 'dark')
  assert.equal(readSavedSplashThemeMode(store), 'dark')
})

test('isTrustedSplashUrl accepts only the bundled splash.html file URL', () => {
  const splashPath = path.join(__dirname, 'splash.html')
  const fileUrl = pathToFileURL(splashPath).href

  assert.equal(isTrustedSplashUrl(fileUrl, splashPath), true)
  assert.equal(isTrustedSplashUrl(`${fileUrl}?v=1#top`, splashPath), true)
  assert.equal(isTrustedSplashUrl('http://127.0.0.1:18765/dashboard', splashPath), false)
  assert.equal(isTrustedSplashUrl(pathToFileURL(path.join(__dirname, 'main.js')).href, splashPath), false)
})

test('createSplashState waits for both backend ready and app load and completes once', () => {
  const state = createSplashState({ isFirstRun: true, theme: 'light' })
  assert.deepEqual(state.getContext(), {
    isFirstRun: true,
    theme: 'light',
    ready: false,
    error: null,
  })

  assert.equal(state.markBackendReady(), false)
  assert.equal(state.isReady(), false)

  assert.equal(state.markAppLoaded(), true)
  assert.equal(state.isReady(), true)
  assert.equal(state.getContext().ready, true)

  assert.equal(state.complete(), true)
  assert.equal(state.complete(), false)
  assert.equal(state.isCompleted(), true)
})
