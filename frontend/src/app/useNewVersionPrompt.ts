import { useEffect } from 'react'
import { toast } from '../ui/toast'

/*
 * A tab keeps running the build it was opened with. After a deploy, offer a
 * refresh instead of letting the learner wonder why a new feature is missing.
 * The build is identified by the hashed entry script in index.html.
 */

const ENTRY = /\/assets\/index-[A-Za-z0-9_-]+\.js/
const CHECK_EVERY_MS = 5 * 60_000
const FIRST_CHECK_MS = 30_000
export const NEW_VERSION_TOAST = 'new-version'

/** The entry script this tab is running; null in the dev server or a build without one. */
export function runningEntry(doc: Document = document): string | null {
  const script = doc.querySelector<HTMLScriptElement>('script[type="module"][src*="/assets/index-"]')
  if (!script) return null
  try { return new URL(script.src, window.location.origin).pathname } catch { return null }
}

/** The entry script of the build the server serves now; bypasses every cache. */
export async function deployedEntry(): Promise<string | null> {
  const res = await fetch('/', { cache: 'no-store', headers: { Accept: 'text/html' } })
  if (!res.ok) return null
  return (await res.text()).match(ENTRY)?.[0] ?? null
}

export function useNewVersionPrompt() {
  useEffect(() => {
    const running = runningEntry()
    if (!running) return
    let offered: string | null = null
    let checking = false
    const check = async () => {
      if (checking || document.visibilityState === 'hidden') return
      checking = true
      try {
        const latest = await deployedEntry().catch(() => null)
        // Ask once per new build; dismissing it waits for the next deploy.
        if (!latest || latest === running || latest === offered) return
        offered = latest
        toast.info('启问有新版本', {
          id: NEW_VERSION_TOAST,
          description: '刷新页面就能用上。如果正在编辑内容，先保存再刷新。',
          duration: 0,
          actions: [{ label: '刷新', variant: 'primary', onClick: () => window.location.reload() }],
        })
      } finally {
        checking = false
      }
    }
    const onVisible = () => { if (document.visibilityState === 'visible') void check() }
    const first = window.setTimeout(() => void check(), FIRST_CHECK_MS)
    const timer = window.setInterval(() => void check(), CHECK_EVERY_MS)
    window.addEventListener('focus', onVisible)
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      window.clearTimeout(first)
      window.clearInterval(timer)
      window.removeEventListener('focus', onVisible)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [])
}
