import { Suspense, lazy, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useLocaleStore, tr } from '../../i18n'

const Prose = lazy(() => import('../../ui/Prose').then(m => ({ default: m.Prose })))

const FALLBACK = '隐私说明暂时不可用，请联系此部署的管理员。'

export function PrivacyPage() {
  const locale = useLocaleStore(st => st.locale)
  const [markdown, setMarkdown] = useState<string>(FALLBACK)
  useEffect(() => {
    const controller = new AbortController()
    fetch(locale === 'en-US' ? '/privacy.en-US.md' : '/privacy.md', { cache: 'no-store', signal: controller.signal })
      .then(async response => {
        if (!response.ok || !(response.headers.get('content-type') || '').includes('text/')) {
          throw new Error('Privacy document unavailable')
        }
        return response.text()
      })
      .then(text => setMarkdown(text || FALLBACK))
      .catch(() => { if (!controller.signal.aborted) setMarkdown(FALLBACK) })
    return () => controller.abort()
  }, [locale])
  return (
    <main style={{ maxWidth: 780, margin: '0 auto', padding: '52px 24px', lineHeight: 1.8 }}>
      <Link to="/login" style={{ display: 'inline-block', marginBottom: 28 }}>← {tr('返回启问')}</Link>
      <Suspense fallback={<p>{tr('正在加载隐私说明…')}</p>}><Prose>{markdown}</Prose></Suspense>
    </main>
  )
}
