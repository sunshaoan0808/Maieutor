import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Button, Notice, Wordmark, toast } from '../../ui'
import { usePageChrome } from '../../app/shell/shellStore'
import { tr } from '../../i18n'
import cs from '../../ui/controls.module.css'
import s from './login.module.css'

const DEEP_LINK_PREFIX = 'maieutor-thin://signin?code='

/** 浏览器登录完成后，把一次性登录码交回桌面原生壳的落点页。 */
export function DesktopHandoffPage() {
  const [params] = useSearchParams()
  const code = params.get('code')?.trim() ?? ''
  const auto = params.get('auto') === '1'
  const [copying, setCopying] = useState(false)
  const autoTriedRef = useRef(false)
  const deepLink = useMemo(() => (code ? DEEP_LINK_PREFIX + encodeURIComponent(code) : ''), [code])

  usePageChrome({ title: tr('桌面登录') })

  const openApp = () => {
    if (!deepLink) return
    window.location.href = deepLink
  }

  // auto=1 时只在挂载后尝试一次深链，失败也保留按钮让用户手动点击。
  useEffect(() => {
    if (!deepLink || !auto || autoTriedRef.current) return
    const timer = window.setTimeout(() => {
      if (autoTriedRef.current) return
      autoTriedRef.current = true
      window.location.href = deepLink
    }, 600)
    return () => window.clearTimeout(timer)
  }, [auto, deepLink])

  const copyCode = async () => {
    if (!code || copying) return
    setCopying(true)
    try {
      await navigator.clipboard.writeText(code)
      toast.success(tr('登录码已复制'))
    } catch {
      toast.error(tr('复制失败，请手动复制登录码'))
    } finally {
      setCopying(false)
    }
  }

  return (
    <div className={s.root} style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <main className={s.panel}>
        <div className={s.card}>
          <Wordmark tile={30} />
          <h1 className={s.cardTitle}>{tr(code ? '桌面登录' : '链接已失效')}</h1>
          {code ? (
            <>
              <p className={s.cardLead}>{tr('确认后回到桌面 App 完成登录。')}</p>
              <a
                className={`${cs.btn} ${cs.primary} ${cs.lg} ${cs.block}`}
                href={deepLink}
                role="button"
                onClick={event => {
                  event.preventDefault()
                  openApp()
                }}
              >
                <span className={cs.btnLabel}>{tr('回到 App')}</span>
              </a>
              <p className={s.foot}>
                <code style={{ overflowWrap: 'anywhere' }}>{code}</code>
              </p>
              <Button block variant="secondary" loading={copying} onClick={() => void copyCode()}>
                {tr('复制登录码')}
              </Button>
            </>
          ) : (
            <>
              <Notice tone="danger">{tr('这个登录链接缺少登录码，请回到 App 重新发起登录。')}</Notice>
              <p className={s.foot}><Link to="/login">{tr('返回登录')}</Link></p>
            </>
          )}
        </div>
      </main>
    </div>
  )
}
