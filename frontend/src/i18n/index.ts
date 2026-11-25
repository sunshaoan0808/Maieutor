import enUS from './en-US.json'
import { create } from 'zustand'
import type { ReactNode } from 'react'
import { captureApiSession } from '../services/sessionScope'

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

function applyLocale(locale: Locale) {
  if (typeof document !== 'undefined') document.documentElement.lang = locale
}

async function saveLocaleBeforeReload(locale: Locale): Promise<void> {
  const session = captureApiSession()
  if (session.userId == null) return
  try {
    await fetch('/api/auth/locale', {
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
  } catch {
    // A failed server sync must not prevent the user from switching UI language.
  }
}

const initialLocale = readLocale()
applyLocale(initialLocale)

interface LocaleState {
  locale: Locale
  setLocale: (locale: Locale) => void
  toggleLocale: () => void
}

export const useLocaleStore = create<LocaleState>((set, get) => ({
  locale: initialLocale,
  setLocale: locale => {
    try { localStorage.setItem(STORAGE_KEY, locale) } catch { /* ignore */ }
    applyLocale(locale)
    set({ locale })
  },
  toggleLocale: () => {
    const locale: Locale = get().locale === 'zh-CN' ? 'en-US' : 'zh-CN'
    try { localStorage.setItem(STORAGE_KEY, locale) } catch { /* ignore */ }
    applyLocale(locale)
    // Reload only after the server language update attempt has finished.
    // Module-level navigation/options are translated at evaluation time.
    if (typeof window !== 'undefined') {
      void saveLocaleBeforeReload(locale).finally(() => window.location.reload())
    } else set({ locale })
  },
}))

export function getLocale(): Locale {
  return useLocaleStore.getState().locale
}

export function tr(source: string): string {
  if (getLocale() === 'zh-CN') return source
  const normalized = source.replace(/\s+/g, ' ').trim()
  return (enUS as Record<string, string>)[normalized] ?? source
}

export function trf(source: string, values: readonly unknown[]): string {
  let out = tr(source)
  values.forEach((value, index) => {
    out = out.split(`{${index}}`).join(String(value ?? ''))
  })
  return out
}

export function trNode(node: ReactNode): ReactNode {
  return typeof node === 'string' ? tr(node) : node
}

export function localeTag(): string {
  return getLocale()
}
