import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { CircleX, RefreshCw } from 'lucide-react'
import { Badge, Button, Notice, Skeleton, Stat, StatGrid, toast } from '../../ui'
import { refreshProfile, type UserProfile } from '../../services/profileApi'
import { qk } from '../../app/queryClient'
import { formatStamp, parseServerTime } from '../../lib/dates'
import { evidenceLimitationLabel, formatMinutes, weakPointsOf } from './reportModel'
import s from './report.module.css'

export function ProfileSection({ profile: p, loading, flash = false }: {
  profile: UserProfile | null | undefined; loading: boolean; flash?: boolean
}) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [refreshing, setRefreshing] = useState(false)
  const evidence = p?.evidence_summary
  const metrics = evidence?.metrics
  const updated = parseServerTime(p?.last_updated)
  const weak = weakPointsOf(p?.weak_points)
  const recompute = async () => {
    setRefreshing(true)
    try {
      const next = await refreshProfile()
      if (!next) throw new Error('refresh failed')
      qc.setQueryData(qk.profile, next)
      toast.success('已按最新记录重新计算')
    } catch { toast.error('重新计算失败，请稍后重试') }
    finally { setRefreshing(false) }
  }
  return (
    <section id="report-profile" className={flash ? `${s.profile} ${s.flash}` : s.profile} aria-labelledby="report-profile-title" tabIndex={-1}>
      <div className={s.profileHead}>
        <div className={s.profileHeadText}>
          <h2 id="report-profile-title" className={s.profileTitle}>学习记录画像 {p?.data_insufficient && <Badge>记录还少</Badge>}</h2>
          <p className={s.profileBody}>基于近期专注与复习记录生成，仅描述已发生的节奏。</p>
        </div>
        <Button size="sm" variant="ghost" icon={<RefreshCw />} loading={refreshing} onClick={() => void recompute()}>重新计算</Button>
      </div>
      {loading ? <Skeleton height={120} radius={12} /> : !evidence || !metrics ? (
        <Notice>暂时没有可用的记录摘要，请稍后重试。缺少记录不代表没有学习。</Notice>
      ) : <>
        <StatGrid cols={3} className={s.evidenceStats}>
          <Stat label="近期结束记录" value={metrics.finished_count} unit="次" foot={`覆盖 ${evidence.coverage.observed_days} 天`} />
          <Stat label="近期完成比例" value={metrics.completion_rate == null ? '未知' : `${Math.round(metrics.completion_rate * 100)}%`} foot={`正常或提前完成 ${metrics.completed_count} 次`} />
          <Stat label="近期实际时长" value={formatMinutes(metrics.actual_minutes)} foot={`${metrics.actual_duration_count} 条有实际时长`} />
        </StatGrid>
        <p className={s.factLine}>累计有效时长 {formatMinutes(p?.lifetime_metrics?.actual_minutes)}（{p?.total_study_days ?? 0} 天）{p?.optimal_hours ? ` · 高频时段 ${p.optimal_hours}` : ''}</p>
        {evidence.coverage.truncated && <Notice tone="warning">记录较多，本次统计只覆盖部分历史。</Notice>}
        <details className={s.metaFold}>
          <summary>统计口径与说明</summary>
          <div className={s.metaFoldBody}>
            <p>
              统计时区：{evidence.time_zone}。{evidence.window ? `近 ${evidence.window.days} 天（${evidence.window.first_local_date} 至 ${evidence.window.last_local_date}），` : ''}按专注结束时间归集。
              实际时长缺失 {metrics.unknown_actual_duration_count} 条；排除演示、未结束或时间不明确等记录 {evidence.coverage.excluded_all_time_count ?? evidence.coverage.excluded_record_count} 条。
            </p>
            {evidence.coverage.unlinked_task_count > 0 && <p>{evidence.coverage.unlinked_task_count} 条记录未关联任务，暂不能比较不同任务的表现。</p>}
            {evidence.limitations.length > 0 && <p>{evidenceLimitationLabel(evidence.limitations[0])}</p>}
            {updated && <p>记录摘要更新于 {formatStamp(updated)}，画像的统计窗口不随上方报告范围切换。</p>}
          </div>
        </details>
      </>}
      {weak.length > 0 && <>
        <p className={s.colTitle}>错题记录中的知识点</p>
        <ul className={s.weak} aria-label="错题知识点">
          {weak.map(kp => <li key={kp}><button type="button" className={s.weakItem} onClick={() => navigate(`/wrong-questions?q=${encodeURIComponent(kp)}`)}><CircleX aria-hidden />{kp}</button></li>)}
        </ul>
      </>}
    </section>
  )
}
