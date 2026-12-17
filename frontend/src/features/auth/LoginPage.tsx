import { useEffect, useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { Eye, EyeOff, Lock, Mail, UserRound } from 'lucide-react'
import { Button, Checkbox, Field, Input, Notice, Segmented, Wordmark, toast } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { requestPasswordResetEmail } from '../../services/authApi'
import { fetchDemoPrefill, type DemoPrefillCredentials } from '../../services/systemApi'
import { clearSavedLogin, getSavedLogin, isDesktopAuthAvailable } from '../../services/desktopAuth'
import { tr, trf, useLocaleStore } from '../../i18n'
import { usePublicConfig, useSourceCodeUrl } from '../../app/useSourceCodeUrl'
import s from './login.module.css'

type Mode = 'login' | 'register' | 'recover'

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

function PasswordInput({
  id,
  value,
  onChange,
  autoComplete,
  invalid,
  placeholder,
}: {
  id: string
  value: string
  onChange: (v: string) => void
  autoComplete: string
  invalid?: boolean
  placeholder?: string
}) {
  useLocaleStore(st => st.locale)
  const [shown, setShown] = useState(false)
  return (
    <Input
      id={id}
      name="password"
      type={shown ? 'text' : 'password'}
      autoComplete={autoComplete}
      value={value}
      onChange={e => onChange(e.target.value)}
      invalid={invalid}
      placeholder={placeholder}
      size="lg"
      prefix={<Lock />}
      suffix={
        <button type="button" className={s.peek} onClick={() => setShown(v => !v)} aria-label={shown ? tr('隐藏密码') : tr('显示密码')}>
          {shown ? <EyeOff /> : <Eye />}
        </button>
      }
    />
  )
}

export function LoginPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const login = useAuthStore(st => st.login)
  const isAuthenticated = useAuthStore(st => st.isAuthenticated)
  const desktop = isDesktopAuthAvailable()
  const sourceCodeUrl = useSourceCodeUrl()
  const [mode, setMode] = useState<Mode>('login')
  const publicConfig = usePublicConfig()
  const firstUser = publicConfig.data?.first_user === true
  const registrationMode = publicConfig.data?.registration_mode
  const contact = publicConfig.data?.account_support_contact?.trim() || ''
  const support = /^https:\/\/[^\s]+$/i.test(contact) ? contact : EMAIL_RE.test(contact) ? `mailto:${contact}` : ''
  // A closed instance must not briefly expose an enabled registration form
  // before public-config resolves (or when the request fails).
  const canRegister = publicConfig.isSuccess && (firstUser || registrationMode === 'open' || registrationMode === 'invite')
  const [username, setUsername] = useState(() => new URLSearchParams(window.location.search).get('username') || '')
  const [invite, setInvite] = useState(() => new URLSearchParams(window.location.search).get('invite') || '')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [userEdited, setUserEdited] = useState(() => Boolean(new URLSearchParams(window.location.search).get('username')))
  const [demoCredentials, setDemoCredentials] = useState<DemoPrefillCredentials | null>(null)
  const [remember, setRemember] = useState(false)
  const [autoLogin, setAutoLogin] = useState(false)
  const [loading, setLoading] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [formError, setFormError] = useState<string | null>(null)
  const [recoverLogin, setRecoverLogin] = useState('')
  const [recoverSent, setRecoverSent] = useState(false)
  const [recoverBusy, setRecoverBusy] = useState(false)
  const [recoverError, setRecoverError] = useState('')
  const locale = useLocaleStore(st => st.locale)
  const toggleLocale = useLocaleStore(st => st.toggleLocale)
  const localeSyncFailed = useLocaleStore(st => st.localeSyncFailed)

  const from = (location.state as { from?: string } | null)?.from ?? new URLSearchParams(location.search).get('next')
  const destination = from && from.startsWith('/') && !from.startsWith('//') && !from.startsWith('/\\') ? from : '/today'

  useEffect(() => {
    if (isAuthenticated) navigate(destination, { replace: true })
  }, [isAuthenticated, navigate, destination])

  useEffect(() => {
    const params = new URLSearchParams(location.search)
    const supplied = params.get('invite')
    let demo = Boolean(params.get('demo'))
    try { demo ||= Boolean(sessionStorage.getItem('maieutor:demo_code')) } catch { /* restricted storage */ }
    if ((supplied || (!demo && params.get('mode') === 'register')) && canRegister) {
      if (supplied) setInvite(supplied)
      setMode('register')
    }
  }, [location.search, canRegister])

  // Exclusive showcase link: prefill demo credentials ONLY when a valid `?demo=` code was supplied.
  useEffect(() => {
    if (desktop || isAuthenticated || demoCredentials || userEdited || mode !== 'login') return
    const params = new URLSearchParams(location.search)
    if (params.get('invite')) return
    const urlCode = params.get('demo')?.trim() || ''
    let savedCode = ''
    try {
      savedCode = sessionStorage.getItem('maieutor:demo_code')?.trim() || ''
      if (urlCode) sessionStorage.setItem('maieutor:demo_code', urlCode)
    } catch {
      // Ignore storage errors in restricted browsing modes.
    }
    const code = urlCode || savedCode
    if (!code) return

    let cancelled = false
    void (async () => {
      try {
        const creds = await fetchDemoPrefill(code)
        if (cancelled || !creds.username || !creds.password) return
        setDemoCredentials(creds)
        setUsername(creds.username)
        setPassword(creds.password)
        if (urlCode && typeof window !== 'undefined') {
          const clean = new URLSearchParams(window.location.search)
          clean.delete('demo')
          const qs = clean.toString()
          window.history.replaceState(window.history.state, '', `${window.location.pathname}${qs ? `?${qs}` : ''}`)
        }
      } catch {
        try {
          sessionStorage.removeItem('maieutor:demo_code')
        } catch {
          // Ignore storage errors.
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [desktop, isAuthenticated, demoCredentials, userEdited, location.search, mode])

  // Desktop: prefill the saved login; auto-login if the learner asked for it.
  useEffect(() => {
    if (!desktop || isAuthenticated) return
    let cancelled = false
    void (async () => {
      const saved = await getSavedLogin()
      if (cancelled || !saved) return
      setUsername(saved.username)
      setPassword(saved.password)
      setRemember(true)
      setAutoLogin(saved.autoLogin)
      if (!saved.autoLogin) return
      setLoading(true)
      try {
        await login(saved.username, saved.password)
        toast.success('已自动登录')
      } catch (e) {
        setFormError(e instanceof Error ? e.message : tr('自动登录失败，请重新登录'))
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [desktop, isAuthenticated, login])

  const validate = (): boolean => {
    const next: Record<string, string> = {}
    const name = username.trim()
    if (!name) next.username = '请输入用户名'
    else if (mode === 'register' && (name.length < 2 || name.length > 50)) next.username = '用户名长度需要在 2 到 50 个字符之间'
    if (mode === 'register') {
      if (registrationMode === 'invite' && !firstUser && !invite.trim()) next.invite = '请输入邀请码'
      if (!email.trim()) next.email = '请输入邮箱'
      else if (!EMAIL_RE.test(email.trim())) next.email = '邮箱格式不正确'
    }
    if (!password) next.password = '请输入密码'
    else if (mode === 'register' && password.length < 12) next.password = '密码至少 12 位'
    setErrors(next)
    return Object.keys(next).length === 0
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null)
    if (!validate()) return
    setLoading(true)
    try {
      if (mode === 'register') {
        if (!canRegister) return
        let created = false
        try {
          await login(username.trim(), password, { signup: {
            email: email.trim(), invite: invite.trim(), onCreated: () => { created = true },
          } })
          toast.success('注册成功，欢迎来到启问')
        } catch (err) {
          if (created) {
            toast.success('注册成功，请登录')
            setMode('login')
          } else setFormError(err instanceof Error ? err.message : tr('注册失败'))
        }
        return
      }
      await login(username.trim(), password, {
        rememberPassword: desktop && remember,
        autoLogin: desktop && remember && autoLogin,
      })
    } catch (err) {
      setFormError(err instanceof Error ? err.message : tr('登录失败'))
    } finally {
      setLoading(false)
    }
  }

  const sendResetEmail = async (event: FormEvent) => {
    event.preventDefault()
    if (!recoverLogin.trim()) { setRecoverError(tr('请输入用户名或邮箱')); return }
    setRecoverError('')
    setRecoverBusy(true)
    try {
      await requestPasswordResetEmail(recoverLogin.trim())
      setRecoverSent(true)
    } catch (error) {
      setRecoverError(error instanceof Error ? error.message : tr('无法发送重置邮件'))
    } finally { setRecoverBusy(false) }
  }

  const clearSaved = async () => {
    try {
      await clearSavedLogin()
      setPassword('')
      setRemember(false)
      setAutoLogin(false)
      toast.success('已清除保存的登录信息')
    } catch (e) {
      toast.error(e instanceof Error ? e.message : tr('清除失败'))
    }
  }

  const switchMode = (m: Mode) => {
    const nextMode = m === 'register' && !canRegister ? 'login' : m
    if (nextMode === 'register' && demoCredentials && !userEdited) {
      setUsername('')
      setPassword('')
    } else if (nextMode === 'login' && !userEdited && demoCredentials) {
      setUsername(demoCredentials.username)
      setPassword(demoCredentials.password)
    }
    setMode(nextMode)
    setErrors({})
    setFormError(null)
    setRecoverSent(false)
    setRecoverError('')
  }

  return (
    <div className={s.root}>
      <Button
        size="sm"
        variant="ghost"
        className={s.localeToggle}
        aria-label={locale === 'zh-CN' ? tr('切换到英文') : 'Switch to Chinese'}
        onClick={toggleLocale}
      >
        中 / EN
      </Button>
      <section className={s.folio} aria-hidden="true">
        <div className={s.folioBrand}>
          <Wordmark tile={30} variant="lockup" />
        </div>
        <div className={s.folioBody}>
          <p className={s.folioKicker}>AI 学习教练</p>
          <h2 className={s.folioTitle}>
            {locale === 'en-US' ? (
              <>Learn <mark>how to learn</mark>.</>
            ) : (
              <>不替你学，<br />教你<mark>会学</mark>。</>
            )}
          </h2>
          <p className={s.folioLead}>
            {locale === 'en-US'
              ? "Maieutor won't do the learning for you. It helps you get better at it: materials, planning, focus, review, and reflection in one loop, with every suggestion traced back to your own learning records."
              : '启问把资料、计划、专注、复习与复盘连成一个闭环。它记得你在哪里卡住，每一条建议都能追溯到你自己的学习记录。'}
          </p>
          <ol className={s.principles}>
            <li className={s.principle}>
              <span className={s.principleIdx}>{locale === 'en-US' ? '01' : '一'}</span>
              <span>
                <span className={s.principleTitle}>先做最关键的一件事</span>
                <span className={s.principleBody}>每天只给一个清楚的下一步，而不是一堆待办。</span>
              </span>
            </li>
            <li className={s.principle}>
              <span className={s.principleIdx}>{locale === 'en-US' ? '02' : '二'}</span>
              <span>
                <span className={s.principleTitle}>依据写在建议旁边</span>
                <span className={s.principleBody}>错题、笔记、复习记录，点开编号就能看到原文。</span>
              </span>
            </li>
            <li className={s.principle}>
              <span className={s.principleIdx}>{locale === 'en-US' ? '03' : '三'}</span>
              <span>
                <span className={s.principleTitle}>学习记录会自动保存</span>
                <span className={s.principleBody}>教练会整理课堂记忆，你可以在记忆页核对和纠正。</span>
              </span>
            </li>
          </ol>
        </div>
        <div className={s.folioFoot}>
          {locale === 'en-US'
            ? 'The name draws on Confucius ("I do not enlighten those who are not eager") and Socrates\' maieutics: no ready-made answers, only questions that help you think it through yourself.'
            : '名字取自《论语》“不愤不启”与苏格拉底的“产婆术”：不直接给答案，用提问帮你自己想明白。'}
        </div>
      </section>

      <main className={s.panel}>
        <div className={s.card}>
          <div className={s.mobileBrand}>
            <Wordmark tile={26} />
            <p>不替你学，教你会学</p>
          </div>
          {localeSyncFailed && <Notice tone="warning" role="status">{tr('界面语言已切换，但账号语言偏好同步失败。请稍后重新切换以重试。')}</Notice>}
          <h1 className={s.cardTitle}>{mode === 'recover' ? tr('找回密码') : mode === 'login' ? tr('欢迎回来') : tr('开始一段学习')}</h1>
          <p className={s.cardLead}>{mode === 'recover' ? tr(publicConfig.data?.email_enabled ? '填写用户名或邮箱，我们会发送一次性重置链接。' : '联系站点管理员获取一次性重置密码链接。') : tr(mode === 'login' ? '登录后继续你的学习闭环。' : '创建账号，数据只属于你。')}</p>

          {new URLSearchParams(location.search).get('deleted') === 'pending' && (
            <>
              <Notice tone="warning">{tr('账号已停用，数据删除尚在进行，请稍后查询处理结果')}</Notice>
              {sessionStorage.getItem('maieutor.local-delete-warning') === '1' && (
                <Notice tone="danger">{tr('账号已停用，但本机缓存清理失败。请在浏览器设置中清除本站数据。')}</Notice>
              )}
            </>
          )}

          {mode !== 'recover' && <div className={s.switcher}>
            <Segmented
              block
              ariaLabel="登录或注册"
              value={mode}
              onChange={switchMode}
              options={[
                { value: 'login', label: tr('登录') },
                ...(canRegister ? [{ value: 'register' as const, label: tr('注册') }] : []),
              ]}
            />
          </div>}
          {firstUser && mode === 'register' && <Notice tone="ink">{tr('这是这个站点的第一个账号，它会成为管理员。')}</Notice>}
          {publicConfig.isPending && <p role="status">{tr('正在读取站点设置…')}</p>}
          {publicConfig.isError && <Notice tone="warning" actions={<Button size="sm" onClick={() => void publicConfig.refetch()}>{tr('重试')}</Button>}>
            {tr('暂时无法读取注册设置，请重试。')}
          </Notice>}
          {mode !== 'recover' && publicConfig.isSuccess && registrationMode === 'closed' && !firstUser && <Notice tone="ink">{tr('这个站点暂未开放注册。')}</Notice>}
          {mode === 'login' && !desktop && demoCredentials && (
            <Notice tone="ink">{tr('已为你填好演示体验账号，直接点击下方「登录」即可体验完整功能。')}</Notice>
          )}

          {mode === 'recover' ? (
            <section className={s.form}>
              {!publicConfig.isSuccess ? null : publicConfig.data.email_enabled ? (
                <form className={s.form} onSubmit={sendResetEmail}>
                  <Field label={tr('用户名或邮箱')} htmlFor="recover-login">
                    <Input id="recover-login" name="recover-login" autoComplete="username" size="lg"
                      value={recoverLogin} onChange={e => setRecoverLogin(e.target.value)} required />
                  </Field>
                  {recoverSent && <Notice tone="success">{trf(
                    '如果这个账号存在并且填写过邮箱，重置链接已经发出，{0} 分钟内有效。没收到的话，看看垃圾邮件。',
                    [publicConfig.data.email_reset_minutes || 30],
                  )}</Notice>}
                  {recoverError && <Notice tone="danger" role="alert">{recoverError}</Notice>}
                  <Button variant="primary" block type="submit" loading={recoverBusy}>{tr('发送重置邮件')}</Button>
                  <p>{tr('收不到邮件？也可以请管理员为你生成重置链接。')}</p>
                </form>
              ) : (
                <>
                  <Notice tone="ink">{support
                    ? <a href={support} target="_blank" rel="noopener noreferrer">{tr('私信站点管理员')}</a>
                    : tr('请通过原邀请或推广渠道私信站点管理员。')}
                    {' '}{tr('请勿在公开评论中发送账号信息或密码。')}</Notice>
                  <details><summary>{tr('自部署管理员操作')}</summary>
                  <p>{tr('如果你就是管理员，在服务器上运行：')}</p>
                  <code style={{ display: 'block', padding: 12, border: '1px solid var(--mx-border)', overflowWrap: 'anywhere' }}>
                    python -m app.cli.accounts reset-link &lt;你的用户名&gt;
                  </code>
                  <Button variant="secondary" onClick={() => void navigator.clipboard?.writeText('python -m app.cli.accounts reset-link <你的用户名>')}>{tr('复制命令')}</Button>
                  </details>
                </>
              )}
              <Button variant="secondary" block onClick={() => switchMode('login')}>{tr('返回登录')}</Button>
            </section>
          ) : <form className={s.form} onSubmit={submit} noValidate>
            <Field label={tr(mode === 'login' ? '用户名或邮箱' : '用户名')} htmlFor={`${mode}-username`} error={errors.username && tr(errors.username)}>
              <Input
                id={`${mode}-username`}
                name="username"
                autoComplete="username"
                size="lg"
                prefix={<UserRound />}
                value={username}
                invalid={!!errors.username}
                onChange={e => {
                  setUserEdited(true)
                  setUsername(e.target.value)
                }}
                autoFocus
              />
            </Field>
            {mode === 'register' && (
              <Field label={tr('邮箱')} htmlFor="register-email" error={errors.email && tr(errors.email)}>
                <Input
                  id="register-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  size="lg"
                  prefix={<Mail />}
                  value={email}
                  invalid={!!errors.email}
                  onChange={e => setEmail(e.target.value)}
                />
              </Field>
            )}
            {mode === 'register' && registrationMode === 'invite' && !firstUser && (
              <Field label={tr('邀请码')} htmlFor="register-invite" error={errors.invite && tr(errors.invite)} hint={tr('向站点管理员索取。')}>
                <Input id="register-invite" name="invite" autoComplete="off" value={invite}
                  invalid={!!errors.invite} onChange={e => setInvite(e.target.value)} size="lg" />
              </Field>
            )}
            <Field
              label={tr('密码')}
              htmlFor={`${mode}-password`}
              error={errors.password && tr(errors.password)}
              hint={mode === 'register' ? tr('至少 12 位，不要包含用户名。') : undefined}
            >
              <PasswordInput
                id={`${mode}-password`}
                value={password}
                onChange={v => {
                  setUserEdited(true)
                  setPassword(v)
                }}
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                invalid={!!errors.password}
              />
            </Field>

            {mode === 'login' && (
              <button type="button" className={s.clearLink} style={{ alignSelf: 'flex-end' }} onClick={() => switchMode('recover')}>{tr('忘记密码？')}</button>
            )}
            {mode === 'login' && desktop && (
              <div className={s.remember}>
                <Checkbox
                  checked={remember}
                  onCheckedChange={v => {
                    setRemember(v)
                    if (!v) setAutoLogin(false)
                  }}
                  label="记住密码"
                />
                <Checkbox checked={autoLogin} disabled={!remember} onCheckedChange={setAutoLogin} label="下次自动登录" />
                <button type="button" className={s.clearLink} onClick={() => void clearSaved()}>
                  清除已保存登录信息
                </button>
              </div>
            )}

            {formError && (
              <Notice tone="danger" role="alert" className={s.formError}>
                {formError}
              </Notice>
            )}

              <Button type="submit" variant="primary" size="lg" block loading={loading} disabled={mode === 'register' && !canRegister} className={s.submit}>
              {mode === 'login' ? tr('登录') : tr('创建账号')}
            </Button>
          </form>}

          {mode !== 'recover' && canRegister && <p className={s.foot}>
            {mode === 'login' ? (
              <>
                {tr('还没有账号？')} <button type="button" onClick={() => switchMode('register')}>{tr('注册一个')}</button>
              </>
            ) : (
              <>
                {tr('已经有账号了？')} <button type="button" onClick={() => switchMode('login')}>{tr('直接登录')}</button>
              </>
            )}
          </p>}
          <p className={s.foot}>
            <Link to="/welcome">{tr('项目介绍')}</Link>
            {' · '}
            <a href="/privacy">隐私说明</a>
            {sourceCodeUrl && <> · <a href={sourceCodeUrl} target="_blank" rel="noopener noreferrer">源代码</a></>}
          </p>
        </div>
      </main>
    </div>
  )
}
