import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button, Notice, Wordmark } from '../../ui'
import { confirmVerificationEmail, getMe } from '../../services/authApi'
import { useAuthStore } from '../../stores/authStore'
import { tr } from '../../i18n'
import s from './login.module.css'

function tokenFromUrl(): string {
  return new URLSearchParams(window.location.search).get('token') || ''
}

export function VerifyEmailPage() {
  const navigate = useNavigate()
  const isAuthenticated = useAuthStore(st => st.isAuthenticated)
  const [token] = useState(tokenFromUrl)
  const [state, setState] = useState<'loading' | 'verified' | 'changed' | 'failed'>('loading')

  useEffect(() => {
    const url = new URL(window.location.href)
    url.searchParams.delete('token')
    window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash)
  }, [])

  useEffect(() => {
    let cancelled = false
    if (!token) { setState('failed'); return }
    void confirmVerificationEmail(token).then(async outcome => {
      if (cancelled) return
      if (isAuthenticated) {
        const fresh = await getMe()
        if (fresh && !cancelled) useAuthStore.setState({ user: fresh })
      }
      if (!cancelled) setState(outcome.status)
    }).catch(() => {
      if (!cancelled) setState('failed')
    })
    return () => { cancelled = true }
  }, [token, isAuthenticated])

  return (
    <div className={s.root} style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <main className={s.panel}>
        <div className={s.card}>
          <Wordmark tile={30} />
          <h1 className={s.cardTitle}>{tr('验证邮箱')}</h1>
          {state === 'loading' ? <p role="status">{tr('正在验证邮箱…')}</p>
            : state === 'failed' ? <Notice tone="danger">{tr('链接无效或已过期。请重新获取。')}</Notice>
            : <Notice tone="success">{tr(state === 'changed' ? '新邮箱已生效。' : '邮箱已验证。')}</Notice>}
          <Button variant="primary" block onClick={() => navigate(isAuthenticated ? '/today' : '/login', { replace: true })}>
            {tr('继续')}
          </Button>
        </div>
      </main>
    </div>
  )
}
