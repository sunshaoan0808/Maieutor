import { Spinner } from '../../ui'
import s from './shell.module.css'

/** Shown while the local backend starts (desktop cold start). */
export function BackendWaiting() {
  return (
    <div role="status" aria-live="polite" className={s.waitingStage}>
      <div className={s.waitingCard}>
        <div className={s.waitingOrb} aria-hidden="true">
          <span className={s.waitingAura} />
          <span className={s.waitingAuraInner} />
          <span className={s.waitingCore}>
            <Spinner size={22} />
          </span>
        </div>
        <div className={s.waitingTitle}>正在连接本地学习服务…</div>
        <div className={s.waitingDesc}>
          第一次启动可能需要十几秒。服务就绪后会自动继续，无需刷新。
        </div>
      </div>
    </div>
  )
}
