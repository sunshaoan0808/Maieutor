import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Button, Input, Field, Notice, Wordmark, toast } from '../../ui'
import { checkPasswordReset, confirmPasswordReset } from '../../services/authApi'
import { tr, trf } from '../../i18n'
import s from './login.module.css'

// Reading the token must be pure: React StrictMode may run state initializers twice.
function tokenFromUrl(): string {
  return new URLSearchParams(window.location.search).get('token') || ''
}

export function ResetPasswordPage() {
  const navigate = useNavigate()
  const [token] = useState(tokenFromUrl)
  useEffect(() => {
    const url = new URL(window.location.href)
    if (!url.searchParams.has('token')) return
    url.searchParams.delete('token')
    // Do not leave reset secrets in the address bar, history or later Referer.
    window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash)
  }, [])
  const [checking, setChecking] = useState(true)
  const [valid, setValid] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [repeat, setRepeat] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    void checkPasswordReset(token).then(value => {
      if (!cancelled) {
        setValid(value.valid)
        setUsername(value.username || '')
      }
    }).catch(() => {
      if (!cancelled) setValid(false)
    }).finally(() => {
      if (!cancelled) setChecking(false)
    })
    return () => { cancelled = true }
  }, [token])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setError('')
    if (password.length < 12) { setError('密码至少 12 位'); return }
    if (password !== repeat) { setError('两次输入的密码不一致'); return }
    setBusy(true)
    try {
      await confirmPasswordReset(token, password)
      toast.success(tr('密码已更新，请用新密码登录。'))
      navigate('/login?username=' + encodeURIComponent(username), { replace: true })
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '设置新密码失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={s.root} style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <main className={s.panel}>
        <div className={s.card}>
          <Wordmark tile={30} />
          <h1 className={s.cardTitle}>{tr('设置新密码')}</h1>
          {checking ? (
            <p role="status">{tr('正在检查链接…')}</p>
          ) : !valid ? (
            <>
              <Notice tone="danger">{tr('链接无效或已过期。请重新获取。')}</Notice>
              <p className={s.foot}><Link to="/login">{tr('返回登录')}</Link></p>
            </>
          ) : (
            <>
              <p className={s.cardLead}>{trf('为 {0} 设置一个新密码。保存后，所有设备都需要重新登录。', [username])}</p>
              <form className={s.form} onSubmit={submit}>
                <Field label={tr('新密码')} hint={tr('至少 12 位，不要包含用户名。')} htmlFor="reset-password">
                  <Input id="reset-password" type="password" autoComplete="new-password" value={password} onChange={e => setPassword(e.target.value)} required />
                </Field>
                <Field label={tr('确认新密码')} htmlFor="reset-repeat">
                  <Input id="reset-repeat" type="password" autoComplete="new-password" value={repeat} onChange={e => setRepeat(e.target.value)} required />
                </Field>
                {error && <Notice role="alert" tone="danger">{tr(error)}</Notice>}
                <Button block variant="primary" type="submit" loading={busy}>{tr('保存新密码')}</Button>
              </form>
              <p className={s.foot}><Link to="/login">{tr('返回登录')}</Link></p>
            </>
          )}
        </div>
      </main>
    </div>
  )
}
