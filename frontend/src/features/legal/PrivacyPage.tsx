import { Suspense, lazy, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useLocaleStore, tr } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import { Notice, Skeleton } from '../../ui'

const Prose = lazy(() => import('../../ui/Prose').then(m => ({ default: m.Prose })))

const FALLBACK = '隐私说明暂时不可用，请联系此部署的管理员。'

type LoadState =
  | { status: 'loading' }
  | { status: 'ready'; markdown: string }
  | { status: 'error' }

export function PrivacyPage() {
  const locale = useLocaleStore(st => st.locale)
  const isAuthenticated = useAuthStore(st => st.isAuthenticated)
  const [state, setState] = useState<LoadState>({ status: 'loading' })
  useEffect(() => {
    const controller = new AbortController()
    setState({ status: 'loading' })
    fetch(locale === 'en-US' ? '/privacy.en-US.md' : '/privacy.md', { cache: 'no-store', signal: controller.signal })
      .then(async response => {
        if (!response.ok || !(response.headers.get('content-type') || '').includes('text/')) {
          throw new Error('Privacy document unavailable')
        }
        return response.text()
      })
      .then(text => {
        if (controller.signal.aborted) return
        if (text.trim()) setState({ status: 'ready', markdown: text })
        else setState({ status: 'error' })
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ status: 'error' })
      })
    return () => controller.abort()
  }, [locale])
  return (
    <main style={{ maxWidth: 780, margin: '0 auto', padding: '52px 24px', lineHeight: 1.8 }}>
      <Link to={isAuthenticated ? '/today' : '/login'} style={{ display: 'inline-block', marginBottom: 28 }}>
        ← {tr('返回启问')}
      </Link>
      {state.status === 'loading' ? (
        <div role="status" aria-label={tr('正在加载隐私说明…')} style={{ display: 'grid', gap: 14 }}>
          <Skeleton height={28} width="45%" radius={8} />
          <Skeleton height={16} width="100%" radius={6} />
          <Skeleton height={16} width="92%" radius={6} />
          <Skeleton height={16} width="78%" radius={6} />
        </div>
      ) : state.status === 'error' ? (
        <Notice tone="warning" role="alert">{tr(FALLBACK)}</Notice>
      ) : (
        <Suspense fallback={<p role="status">{tr('正在加载隐私说明…')}</p>}>
          <Prose>{state.markdown}</Prose>
        </Suspense>
      )}
    </main>
  )
}
