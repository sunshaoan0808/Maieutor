import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { ArrowUpRight, CheckCircle2, ChevronDown, ChevronUp, Circle, CircleDot, Route } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { getLearningRoadmap, type RoadmapStatus } from '../../services/learningRoadmapApi'
import s from './coachRoadmapMini.module.css'

const STORAGE_KEY = 'mx_coach_roadmap_mini_open'

function readOpenPref(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

function statusLabel(status: RoadmapStatus): string {
  if (status === 'mastered') return tr('已掌握')
  if (status === 'learning') return tr('学习中')
  if (status === 'needs_validation') return tr('待验证')
  return tr('未开始')
}

export function CoachRoadmapMiniCard({ userId }: { userId?: number }) {
  const navigate = useNavigate()
  const [open, setOpen] = useState<boolean>(readOpenPref)
  const wrapRef = useRef<HTMLDivElement | null>(null)

  const { data: roadmap, isLoading } = useQuery({
    queryKey: ['coach', 'roadmap-mini', userId],
    queryFn: () => getLearningRoadmap('auto'),
    enabled: Boolean(userId),
    staleTime: 60_000,
    retry: false,
  })

  const toggle = useCallback((next: boolean) => {
    setOpen(next)
    try {
      localStorage.setItem(STORAGE_KEY, next ? '1' : '0')
    } catch {
      /* ignore storage errors */
    }
  }, [])

  useEffect(() => {
    if (!open) return
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null
      if (target && wrapRef.current?.contains(target)) return
      toggle(false)
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        toggle(false)
      }
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open, toggle])

  const stats = useMemo(() => {
    if (!roadmap) return { mastered: 0, total: 0, pct: 0 }
    const allNodes = roadmap.stages.flatMap(stage => stage.nodes)
    const total = roadmap.summary?.required_total > 0 ? roadmap.summary.required_total : allNodes.length
    const mastered = roadmap.summary?.required_total > 0
      ? roadmap.summary.mastered
      : allNodes.filter(node => node.status === 'mastered').length
    const pct = total > 0 ? Math.min(100, Math.max(0, Math.round((mastered / total) * 100))) : 0
    return { mastered, total, pct }
  }, [roadmap])

  if (!userId) return null

  const title = roadmap?.goal?.title || roadmap?.direction?.title || tr('学习进度')

  return (
    <div ref={wrapRef} className={s.wrap}>
      <button
        type="button"
        className={s.pill}
        data-open={open || undefined}
        aria-expanded={open}
        aria-label={open ? tr('收起学习进度') : tr('展开学习进度')}
        onClick={() => toggle(!open)}
      >
        <Route size={13} className={s.pillIcon} aria-hidden />
        <span className={s.pillLabel}>{tr('学习进度')}</span>
        {stats.total > 0 && (
          <>
            <span className={s.pillMetric}>{stats.mastered}/{stats.total}</span>
            <span className={s.miniTrack} aria-hidden>
              <span className={s.miniFill} style={{ width: `${stats.pct}%` }} />
            </span>
            <span className={s.pillPct}>{stats.pct}%</span>
          </>
        )}
        <ChevronDown size={13} className={s.chevron} data-open={open || undefined} aria-hidden />
      </button>

      {open && (
        <div className={s.card} role="region" aria-label={tr('学习路线进度')}>
          <header className={s.head}>
            <div className={s.headLeft}>
              <Route size={13} className={s.pillIcon} aria-hidden />
              <span className={s.headTitle} title={title}>{title}</span>
            </div>
            <div className={s.headRight}>
              {stats.total > 0 && (
                <span className={s.countBadge}>{trf('已掌握 {0}/{1}', [stats.mastered, stats.total])}</span>
              )}
              <button
                type="button"
                className={s.collapseBtn}
                aria-expanded={true}
                aria-label={tr('收起学习进度')}
                onClick={() => toggle(false)}
              >
                <ChevronUp size={14} aria-hidden />
              </button>
            </div>
          </header>

          {stats.total > 0 && (
            <div className={s.progressRow}>
              <div className={s.track} aria-hidden>
                <div className={s.fill} style={{ width: `${stats.pct}%` }} />
              </div>
              <span className={s.pctLabel}>{stats.pct}%</span>
            </div>
          )}

          {isLoading ? (
            <p className={s.emptyText}>{tr('正在查看学习进度…')}</p>
          ) : !roadmap || roadmap.stages.length === 0 || stats.total === 0 ? (
            <div className={s.emptyBox}>
              <span className={s.emptyText}>{tr('暂未生成学习路线')}</span>
              <button
                type="button"
                className={s.linkBtn}
                onClick={() => {
                  toggle(false)
                  navigate('/roadmap')
                }}
              >
                <span>{tr('前往设置路线')}</span>
                <ArrowUpRight size={12} aria-hidden />
              </button>
            </div>
          ) : (
            <div className={s.stageList}>
              {roadmap.stages.map(stage => {
                const doneCount = stage.nodes.filter(n => n.status === 'mastered').length
                return (
                  <div key={stage.key} className={s.stage}>
                    <div className={s.stageHead}>
                      <span className={s.stageTitle} title={stage.title}>{stage.title}</span>
                      <span className={s.stageCount}>{doneCount}/{stage.nodes.length}</span>
                    </div>
                    <ul className={s.nodeList}>
                      {stage.nodes.map(node => (
                        <li key={node.key} className={s.nodeRow} data-status={node.status}>
                          {node.status === 'mastered' ? (
                            <CheckCircle2 size={12} className={s.iconMastered} aria-hidden />
                          ) : node.status === 'learning' || node.status === 'needs_validation' ? (
                            <CircleDot size={12} className={s.iconActive} aria-hidden />
                          ) : (
                            <Circle size={12} className={s.iconIdle} aria-hidden />
                          )}
                          <span className={s.nodeTitle} title={node.title}>{node.title}</span>
                          <span className={s.nodeState}>{statusLabel(node.status)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )
              })}
            </div>
          )}

          <footer className={s.foot}>
            <button
              type="button"
              className={s.footerBtn}
              onClick={() => {
                toggle(false)
                navigate('/roadmap')
              }}
            >
              <span>{tr('查看完整路线')}</span>
              <ArrowUpRight size={13} aria-hidden />
            </button>
          </footer>
        </div>
      )}
    </div>
  )
}
