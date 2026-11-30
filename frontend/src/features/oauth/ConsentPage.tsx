import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { Check, ShieldAlert } from 'lucide-react'
import { Button, Notice, Segmented, Spinner, Wordmark, toast } from '../../ui'
import { ApiRequestError, getApiErrorMessage } from '../../services/apiClient'
import { decideConsent, getConsentRequest, leaveFor, safeRedirectTarget } from '../../services/oauthApi'
import { useAuthStore } from '../../stores/authStore'
import { parseServerTime } from '../../lib/dates'
import { lifetimeLabel, scopeText } from './oauthText'
import { trf } from '../../i18n'
import s from './consent.module.css'

const MAX_TIMEOUT_MS = 2_147_483_647

/**
 * OAuth consent: an MCP client such as ChatGPT asks to connect to this Mnemox account.
 * Nothing is approved without an explicit click; the backend only shows the request to the
 * browser that opened the authorize URL.
 */
export function ConsentPage() {
  const [params] = useSearchParams()
  const requestId = params.get('request') ?? ''
  const logout = useAuthStore(st => st.logout)
  const [lifetime, setLifetime] = useState<string | null>(null)
  const [deciding, setDeciding] = useState<'allow' | 'deny' | null>(null)
  const [leavingTo, setLeavingTo] = useState<string | null>(null)
  const [expired, setExpired] = useState(false)
  const decidingRef = useRef(false)

  const request = useQuery({
    queryKey: ['oauth', 'consent', requestId],
    queryFn: () => getConsentRequest(requestId),
    enabled: requestId !== '',
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  })

  const refetchRef = useRef(request.refetch)
  useEffect(() => {
    refetchRef.current = request.refetch
  }, [request.refetch])

  useEffect(() => {
    const expiresAt = request.data?.expires_at
    if (!expiresAt) {
      setExpired(false)
      return
    }
    const expiresMs = parseServerTime(expiresAt)?.getTime()
    if (expiresMs === undefined) {
      setExpired(false)
      return
    }
    let timer: number | null = null
    const schedule = () => {
      const remaining = expiresMs - Date.now()
      if (remaining <= 0) {
        setExpired(true)
        return
      }
      setExpired(false)
      timer = window.setTimeout(() => {
        if (Date.now() >= expiresMs) setExpired(true)
        else schedule()
      }, Math.min(remaining, MAX_TIMEOUT_MS))
    }
    schedule()
    return () => {
      if (timer !== null) window.clearTimeout(timer)
    }
  }, [request.data?.expires_at, request.dataUpdatedAt])

  useEffect(() => {
    const onPageShow = (event: PageTransitionEvent) => {
      if (!event.persisted) return
      decidingRef.current = false
      setDeciding(null)
      setLeavingTo(null)
      if (requestId) {
        void refetchRef.current()
      }
    }
    window.addEventListener('pageshow', onPageShow)
    return () => window.removeEventListener('pageshow', onPageShow)
  }, [requestId])

  const gone =
    requestId === '' ||
    (request.error instanceof ApiRequestError && request.error.status === 404) ||
    (!leavingTo && expired)

  const decide = async (approve: boolean) => {
    if (!request.data || decidingRef.current || expired) return
    decidingRef.current = true
    setDeciding(approve ? 'allow' : 'deny')
    try {
      const days = Number(lifetime ?? request.data.default_lifetime_days)
      const { redirect_to } = await decideConsent(requestId, approve, days)
      const target = safeRedirectTarget(redirect_to)
      if (!target) {
        toast.error('授权结果的跳转地址无效')
        decidingRef.current = false
        setDeciding(null)
        return
      }
      setLeavingTo(request.data.redirect_host ?? request.data.client.name)
      leaveFor(target)
    } catch (error) {
      decidingRef.current = false
      setDeciding(null)
      if (error instanceof ApiRequestError && error.status === 404) {
        void request.refetch()
        return
      }
      toast.error(getApiErrorMessage(error, '没能完成授权，请回到 ChatGPT 重新连接'))
    }
  }

  let body
  if (gone) {
    body = (
      <section className={s.state} aria-live="polite">
        <h1 className={s.title}>这个授权请求已经失效</h1>
        <p className={s.lead}>回到 ChatGPT 重新连接启问。授权链接 10 分钟内有效，并且只能在发起它的浏览器里打开。</p>
        <Link className={s.textLink} to="/today">回到启问</Link>
      </section>
    )
  } else if (request.isPending) {
    body = (
      <div className={s.loading} role="status" aria-label="正在读取授权请求">
        <Spinner size={18} />
      </div>
    )
  } else if (request.isError || !request.data) {
    body = (
      <section className={s.state}>
        <h1 className={s.title}>读取授权请求失败</h1>
        <p className={s.lead}>{getApiErrorMessage(request.error, '请稍后再试。')}</p>
        <Button size="sm" onClick={() => void request.refetch()}>重试</Button>
      </section>
    )
  } else if (leavingTo) {
    body = (
      <section className={s.state} role="status">
        <Spinner size={18} />
        <p className={s.lead}>{`正在回到 ${leavingTo}…`}</p>
      </section>
    )
  } else {
    const data = request.data
    const chosen = lifetime ?? String(data.default_lifetime_days)
    body = (
      <>
        <header className={s.head}>
          <p className={s.kicker}>授权连接</p>
          <h1 className={s.title} id="consent-title">{trf('{0} 想连接你的启问', [data.client.name])}</h1>
          <p className={s.sub}>{`来自 ${data.client.host ?? data.client.id}`}</p>
        </header>

        <div className={s.sheet}>
          <div className={s.block}>
            <span className={s.label}>启问账号</span>
            <div className={s.account}>
              <strong className={s.username}>{data.account.username}</strong>
              <Button size="sm" variant="ghost" onClick={() => logout()} disabled={deciding !== null}>
                换个账号
              </Button>
            </div>
          </div>

          <div className={s.block}>
            <span className={s.label}>允许它</span>
            <ul className={s.scopes}>
              {data.scopes.map(scope => (
                <li key={scope.scope} className={s.scope}>
                  <Check aria-hidden="true" className={s.scopeIcon} />
                  <span>{scopeText(scope)}</span>
                </li>
              ))}
            </ul>
            <p className={s.note}>它拿不到你的密码和 AI 模型密钥，也不能删除你的数据。</p>
          </div>

          <div className={s.block}>
            <span className={s.label} id="consent-lifetime">保持连接</span>
            <Segmented
              size="sm"
              ariaLabel="保持连接的时长"
              value={chosen}
              onChange={setLifetime}
              options={data.lifetime_days_options.map(days => ({ value: String(days), label: lifetimeLabel(days) }))}
            />
            <p className={s.note}>这么久不用，就需要重新连接。</p>
          </div>
        </div>

        <Notice tone="warning" icon={<ShieldAlert />} className={s.warning}>
          {`只有在你刚刚从 ${data.client.name} 发起连接时，才点“允许连接”。允许后会回到 ${data.redirect_host ?? data.client.name}。`}
        </Notice>

        <div className={s.actions}>
          <Button onClick={() => void decide(false)} loading={deciding === 'deny'} disabled={deciding !== null}>
            拒绝
          </Button>
          <Button variant="primary" onClick={() => void decide(true)} loading={deciding === 'allow'} disabled={deciding !== null}>
            允许连接
          </Button>
        </div>
        <p className={s.foot}>之后可以在「设置 → 已连接应用」里随时断开。</p>
      </>
    )
  }

  return (
    <div className={s.root}>
      <main className={s.card} aria-labelledby={request.data && !gone ? 'consent-title' : undefined}>
        <div className={s.brand}>
          <Wordmark tile={26} />
        </div>
        {body}
      </main>
    </div>
  )
}
