import { Component, type ErrorInfo, type ReactNode } from 'react'

const RELOAD_KEY = 'mx_chunk_reload_once'

function isChunkLoadFailure(error: Error): boolean {
  return /ChunkLoadError|Loading chunk|Failed to fetch dynamically imported module|Importing a module script failed|preloadError/i.test(error.message)
}

export function recoverStaleChunk(error: Error): boolean {
  if (!isChunkLoadFailure(error)) return false
  try {
    if (sessionStorage.getItem(RELOAD_KEY) === '1') return false
    sessionStorage.setItem(RELOAD_KEY, '1')
    window.location.reload()
    return true
  } catch {
    return false
  }
}

export function clearChunkReloadGuard(): void {
  try { sessionStorage.removeItem(RELOAD_KEY) } catch { /* disabled storage */ }
}

type Props = { children: ReactNode; scope?: 'app' | 'page' }
type State = { failed: boolean }

export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  componentDidCatch(error: Error, _info: ErrorInfo): void {
    recoverStaleChunk(error)
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <main role="alert" style={{ minHeight: this.props.scope === 'page' ? 300 : '70vh', display: 'grid', placeItems: 'center', padding: 24 }}>
        <div style={{ maxWidth: 420, textAlign: 'center', color: 'var(--mx-text)' }}>
          <h2>这个页面出了点问题</h2>
          <p>可以刷新重试，或返回今天。</p>
          <div style={{ display: 'flex', justifyContent: 'center', gap: 16 }}>
            <button type="button" onClick={() => window.location.reload()}>刷新页面</button>
            <a href="/today">回到今天</a>
          </div>
        </div>
      </main>
    )
  }
}
