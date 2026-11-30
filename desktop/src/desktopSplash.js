const path = require('node:path')
const { pathToFileURL } = require('node:url')

const INTRO_SEEN_PREF_KEY = 'maieutor.introSeen'
const THEME_MODE_PREF_KEY = 'maieutor.themeMode'

function resolveSplashTheme({ savedMode, shouldUseDarkColors } = {}) {
  if (savedMode === 'dark') return 'dark'
  if (savedMode === 'warm' || savedMode === 'light') return 'light'
  return shouldUseDarkColors ? 'dark' : 'light'
}

function getSplashBackgroundColor(theme) {
  return theme === 'dark' ? '#131210' : '#F4F1EA'
}

function isFirstRunIntro(preferenceStore) {
  if (!preferenceStore || typeof preferenceStore.get !== 'function') return true
  return preferenceStore.get(INTRO_SEEN_PREF_KEY) !== true
}

function markIntroSeen(preferenceStore) {
  if (!preferenceStore || typeof preferenceStore.set !== 'function') return false
  preferenceStore.set(INTRO_SEEN_PREF_KEY, true)
  return true
}

function readSavedSplashThemeMode(preferenceStore) {
  if (!preferenceStore || typeof preferenceStore.get !== 'function') return null
  const value = preferenceStore.get(THEME_MODE_PREF_KEY)
  return value === 'dark' || value === 'warm' || value === 'light' || value === 'system'
    ? value
    : null
}

function normalizeFileHref(value) {
  try {
    const parsed = new URL(String(value || ''))
    if (parsed.protocol !== 'file:') return null
    parsed.search = ''
    parsed.hash = ''
    return parsed.href.toLowerCase()
  } catch {
    return null
  }
}

function isTrustedSplashUrl(senderUrl, splashFilePath) {
  if (!splashFilePath) return false
  const expected = normalizeFileHref(pathToFileURL(path.resolve(splashFilePath)).href)
  const actual = normalizeFileHref(senderUrl)
  return Boolean(expected && actual && actual === expected)
}

function createSplashState({ isFirstRun = true, theme = 'light' } = {}) {
  let backendReady = false
  let appLoaded = false
  let errorMessage = null
  let completed = false

  return {
    getContext() {
      return {
        isFirstRun: Boolean(isFirstRun),
        theme: theme === 'dark' ? 'dark' : 'light',
        ready: backendReady && appLoaded,
        error: errorMessage,
      }
    },

    markBackendReady() {
      backendReady = true
      return backendReady && appLoaded
    },

    markAppLoaded() {
      appLoaded = true
      return backendReady && appLoaded
    },

    markError(message) {
      errorMessage = String(message || '启动失败')
      return errorMessage
    },

    isReady() {
      return backendReady && appLoaded
    },

    complete() {
      if (completed) return false
      completed = true
      return true
    },

    isCompleted() {
      return completed
    },
  }
}

module.exports = {
  INTRO_SEEN_PREF_KEY,
  THEME_MODE_PREF_KEY,
  createSplashState,
  getSplashBackgroundColor,
  isFirstRunIntro,
  isTrustedSplashUrl,
  markIntroSeen,
  readSavedSplashThemeMode,
  resolveSplashTheme,
}
