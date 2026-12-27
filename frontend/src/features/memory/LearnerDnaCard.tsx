import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Dna, Loader2 } from 'lucide-react'
import { tr } from '../../i18n'
import { getLearnerDna, type LearnerDnaResponse } from '../../services/memoryApi'
import s from './learnerDnaCard.module.css'

/**
 * Slim entry ribbon on 长期记忆 linking cleanly to the dedicated /dna dossier.
 * Respects Option A zero-noise gating: completely hidden when idle & below
 * evidence threshold; shows a quiet single-line strip while distilling or ready.
 */
export function LearnerDnaCard() {
  const query = useQuery<LearnerDnaResponse | null>({
    queryKey: ['memory', 'learner-dna'],
    enabled: typeof getLearnerDna === 'function',
    queryFn: async () => {
      if (typeof getLearnerDna !== 'function') return null
      return getLearnerDna()
    },
    staleTime: 15_000,
    refetchInterval: q => {
      const status = q.state.data?.job_status
      return status === 'pending' || status === 'running' ? 4000 : false
    },
  })

  if (query.isLoading || !query.data) return null
  const { ready, job_status: jobStatus, item } = query.data
  const dna = item?.dna
  const isActive = jobStatus === 'pending' || jobStatus === 'running'

  // Option A: below evidence threshold & idle -> render nothing.
  if (!ready || !dna) {
    if (!isActive) return null
    return (
      <section className={s.ribbon} data-state="distilling" role="region" aria-label={tr('我的学习 DNA')}>
        <div className={s.left}>
          <span className={s.emblem} data-active="true" aria-hidden>
            <Loader2 size={14} strokeWidth={1.6} className={s.spin} />
          </span>
          <div className={s.copy}>
            <div className={s.metaLine}>
              <span className={s.title}>{tr('我的学习 DNA')}</span>
              <span className={s.pill} data-tone="active">
                <i className={s.dot} aria-hidden />
                {jobStatus === 'running' ? tr('提纯中…') : tr('排队中')}
              </span>
            </div>
            <p className={s.excerpt}>
              {tr('正在后台自动提炼专属认知档案，完成后自动生效。')}
            </p>
          </div>
        </div>
        <Link to="/dna" className={s.actionLink}>
          <span>{tr('查看进度')}</span>
          <ArrowRight size={13.5} strokeWidth={1.5} aria-hidden />
        </Link>
      </section>
    )
  }

  const versionNum = item?.version ?? dna.version ?? 1

  return (
    <section className={s.ribbon} role="region" aria-label={tr('我的学习 DNA')}>
      <div className={s.left}>
        <span className={s.emblem} data-active={isActive ? 'true' : undefined} aria-hidden>
          {isActive ? (
            <Loader2 size={14} strokeWidth={1.6} className={s.spin} />
          ) : (
            <Dna size={14} strokeWidth={1.6} />
          )}
        </span>
        <div className={s.copy}>
          <div className={s.metaLine}>
            <span className={s.title}>{tr('我的学习 DNA')}</span>
            <span className={s.pill} data-tone={isActive ? 'active' : 'ready'}>
              <i className={s.dot} aria-hidden />
              {isActive
                ? jobStatus === 'running'
                  ? tr('重新提纯中…')
                  : tr('排队中')
                : `v${versionNum} · ${tr('已自动注入教练')}`}
            </span>
          </div>
          {dna.absorption_style && (
            <p className={s.excerpt}>{dna.absorption_style}</p>
          )}
        </div>
      </div>

      <Link to="/dna" className={s.actionLink}>
        <span>{tr('查看完整档案')}</span>
        <ArrowRight size={13.5} strokeWidth={1.5} aria-hidden />
      </Link>
    </section>
  )
}
