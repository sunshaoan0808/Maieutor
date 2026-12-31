import { create } from 'zustand'
import type { ReactNode } from 'react'
import { captureApiSession } from '../services/sessionScope'

let enCatalog: Record<string, string> | null = null
let enCatalogPromise: Promise<Record<string, string>> | null = null

/** Register a preloaded English catalog (used by Vitest setup or lazy chunk loader). */
export function registerEnCatalog(catalog: Record<string, string> | null): void {
  enCatalog = catalog
  if (!catalog) {
    enCatalogPromise = null
  }
}

export type Locale = 'zh-CN' | 'en-US'

const STORAGE_KEY = 'mx_locale'

function readLocale(): Locale {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved === 'zh-CN' || saved === 'en-US') return saved
  } catch {
    // storage can be unavailable in restricted browser contexts
  }
  // Mnemox stays Chinese by default. English is an explicit user choice.
  return 'zh-CN'
}

const DOC_TITLE_ZH = '启问 Maieutor · AI 学习教练'
const DOC_TITLE_EN = 'Maieutor · AI Learning Coach'

function applyLocale(locale: Locale) {
  if (typeof document === 'undefined') return
  document.documentElement.lang = locale
  if (!document.title || document.title === DOC_TITLE_ZH || document.title === DOC_TITLE_EN) {
    document.title = locale === 'en-US' ? DOC_TITLE_EN : DOC_TITLE_ZH
  }
}

let localeSync = Promise.resolve()
let localeRevision = 0

function syncLocale(locale: Locale) {
  const session = captureApiSession()
  const revision = ++localeRevision
  useLocaleStore.setState({ localeSyncFailed: false })
  if (session.userId == null) return
  // Serialize writes so rapid toggles cannot leave the server at an older locale.
  localeSync = localeSync.then(async () => {
    try {
      session.assertActive()
      const response = await fetch('/api/auth/locale', {
        method: 'PUT',
        credentials: 'same-origin',
        signal: AbortSignal.any([session.signal, AbortSignal.timeout(2500)]),
        headers: {
          'Content-Type': 'application/json',
          'X-Mnemox-Locale': locale,
          'X-Mnemox-User-Id': String(session.userId),
        },
        body: JSON.stringify({ locale }),
      })
      if (!response.ok) throw new Error('Locale sync failed')
    } catch {
      if (!session.signal.aborted && revision === localeRevision) {
        useLocaleStore.setState({ localeSyncFailed: true })
      }
    }
  })
}

const initialLocale = readLocale()
applyLocale(initialLocale)

interface LocaleState {
  locale: Locale
  catalogVersion: number
  localeSyncFailed: boolean
  setLocale: (locale: Locale) => void
  toggleLocale: () => void
}

/** Lazily load the English translation bundle only when en-US is active or requested. */
export async function ensureLocaleLoaded(locale: Locale = getLocale()): Promise<void> {
  if (locale !== 'en-US' || enCatalog) return
  if (!enCatalogPromise) {
    enCatalogPromise = import('./en-US.json')
      .then(mod => {
        enCatalog = mod.default as Record<string, string>
        useLocaleStore.setState(state => ({ catalogVersion: state.catalogVersion + 1 }))
        return enCatalog
      })
      .catch(err => {
        enCatalogPromise = null
        throw err
      })
  }
  await enCatalogPromise
}

export const useLocaleStore = create<LocaleState>((set, get) => ({
  locale: initialLocale,
  catalogVersion: 0,
  localeSyncFailed: false,
  setLocale: locale => {
    ++localeRevision
    try { localStorage.setItem(STORAGE_KEY, locale) } catch { /* ignore */ }
    applyLocale(locale)
    set({ locale, localeSyncFailed: false })
    if (locale === 'en-US' && !enCatalog) {
      void ensureLocaleLoaded('en-US').catch(() => {})
    }
  },
  toggleLocale: () => {
    const locale: Locale = get().locale === 'zh-CN' ? 'en-US' : 'zh-CN'
    get().setLocale(locale)
    syncLocale(locale)
  },
}))

export function getLocale(): Locale {
  return useLocaleStore.getState().locale
}

export function tr(source: string): string {
  if (getLocale() === 'zh-CN' || !enCatalog) return source
  const normalized = source.replace(/\s+/g, ' ').trim()
  return enCatalog[normalized] ?? source
}

export function trf(source: string, values: readonly unknown[]): string {
  // Replace the template only once; user text containing "{1}" is not a token.
  return tr(source).replace(/\{(\d+)\}/g, (token, index: string) => {
    const position = Number(index)
    return position < values.length ? String(values[position] ?? '') : token
  })
}

export function trNode(node: ReactNode): ReactNode {
  return typeof node === 'string' ? tr(node) : node
}

export function localeTag(): string {
  return getLocale()
}
