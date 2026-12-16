import { useState, type CSSProperties } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, BookOpen, ChevronDown, Library, Network, Sparkles, Star, Timer } from 'lucide-react'
import { Badge, Button, Empty, Notice, Skeleton } from '../../ui'
import { getMasteryMap } from '../../services/learningApi'
import { getLearningRecommendations, listLearnerConcepts } from '../../services/learnerModelApi'
import { qk } from '../../app/queryClient'
import { tr, trf } from '../../i18n'
import {
  LEVEL_LABEL,
  RECOMMENDATION_META,
  type Level,
  chapterMatrix,
  levelColor,
  overviewOf,
  pct,
  recommendationRoute,
} from '../mastery/masteryModel'
import s from './materialMastery.module.css'

const RAMP = [1, 2, 3, 4, 5] as const

function starRatingOf(score: number | null, level: Level, missed: number): number {
  if (score != null) return Math.max(0, Math.min(5, Math.round(score / 20)))
  if (missed > 0) return 1
  return Math.max(0, Math.min(5, level))
}

function MasteryStars({ rating, label }: { rating: number; label: string }) {
  return (
    <span className={s.stars} role="img" aria-label={label} title={label}>
      {RAMP.map(n => (
        <Star
          key={n}
          size={12}
          className={s.star}
          data-filled={n <= rating || undefined}
          aria-hidden="true"
        />
      ))}
    </span>
  )
}

export function MaterialMasteryPanel({ embedded = false }: { embedded?: boolean }) {
  const navigate = useNavigate()
  const [moreRecsOpen, setMoreRecsOpen] = useState(false)
  const [expandedIds, setExpandedIds] = useState<Record<number, boolean>>({})

  const toggleBook = (id: number) => {
    setExpandedIds(prev => ({ ...prev, [id]: !prev[id] }))
  }

  const map = useQuery({ queryKey: qk.masteryMap, queryFn: getMasteryMap, staleTime: 60_000 })
  const concepts = useQuery({ queryKey: ['learner', 'concepts'], queryFn: () => listLearnerConcepts(300), staleTime: 60_000 })
  const recs = useQuery({ queryKey: ['learner', 'recommendations'], queryFn: () => getLearningRecommendations(6), staleTime: 60_000, retry: false })

  const list = Array.isArray(concepts.data) ? concepts.data : []
  const ov = overviewOf(list)
  const matrix = chapterMatrix(map.data && Array.isArray(map.data.materials) ? map.data : undefined)
  const chapterCount = matrix.reduce((n, m) => n + m.chapters.length, 0)
  const recItems = Array.isArray(recs.data?.items) ? recs.data.items : []
  const topRec = recItems[0] ?? null
  const extraRecs = recItems.slice(1)

  return (
    <div className={s.wrap} data-embedded={embedded || undefined}>
      {/* Compact mastery overview bar */}
      <section className={s.summaryBar} aria-label={tr('资料掌握概览')}>
        <div className={s.summaryCopy}>
          <strong>{embedded ? tr('章节与资料掌握') : tr('资料掌握谱')}</strong>
          <span>
            {chapterCount > 0 ? trf('{0} 份资料 · {1} 个章节', [matrix.length, chapterCount]) : tr('按资料章节查看掌握度热力分布')}
            {ov.confirmed > 0 && (
              <>
                {' · '}
                {trf('已确认 {0} 个概念', [ov.confirmed])}
                {ov.average != null ? ` · ${trf('平均 {0}', [ov.average])}` : ''}
                {ov.weak > 0 ? ` · ${trf('{0} 个偏弱', [ov.weak])}` : ''}
              </>
            )}
          </span>
        </div>
        <div className={s.summaryRight}>
          <div className={s.legend} aria-hidden="true">
            <span>{tr('不牢')}</span>
            <span className={s.ramp}>
              {RAMP.map(l => (
                <i key={l} style={{ '--c': levelColor(l) } as CSSProperties} />
              ))}
            </span>
            <span>{tr('扎实')}</span>
          </div>
          <Button size="sm" variant="secondary" onClick={() => navigate('/graph')}>
            <Network size={14} aria-hidden="true" /> {tr('打开知识星图')}
          </Button>
        </div>
      </section>

      {/* Single-line next practice focus ribbon */}
      {topRec ? (
        <section className={s.nextRibbon} aria-label={tr('接下来最值得练')}>
          <div className={s.nextMain}>
            <div className={s.nextCopy}>
              <div className={s.nextKicker}>
                <Sparkles size={13} aria-hidden="true" />
                <span>{tr('接下来最值得练')}</span>
                <Badge tone={RECOMMENDATION_META[topRec.task_type].tone}>
                  {RECOMMENDATION_META[topRec.task_type].label}
                </Badge>
              </div>
              <div className={s.nextTitleRow}>
                <button
                  type="button"
                  className={s.nextConceptLink}
                  onClick={() => navigate(`/graph?concept=${topRec.concept_id}`)}
                >
                  {topRec.concept_name}
                </button>
                <span className={s.nextMeta}>
                  {trf('约 {0} 分钟', [topRec.estimated_minutes])} · {trf('掌握 {0}', [pct(topRec.mastery_estimate)])}
                  {topRec.blocked_concept_name ? ` · ${trf('卡住了「{0}」', [topRec.blocked_concept_name])}` : ''}
                </span>
              </div>
              <p className={s.nextReason}>{topRec.reason}</p>
            </div>
            <div className={s.nextActions}>
              <Button size="sm" variant="primary" onClick={() => navigate(recommendationRoute(topRec))}>
                {topRec.suggested_action || tr('立即巩固')} <ArrowRight size={14} aria-hidden="true" />
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => navigate(`/pomodoro?focus_title=${encodeURIComponent(topRec.concept_name)}&quick=${Math.max(10, Math.min(60, topRec.estimated_minutes || 25))}`)}
              >
                <Timer size={14} aria-hidden="true" /> {tr('去专注')}
              </Button>
              {extraRecs.length > 0 && (
                <button
                  type="button"
                  className={s.moreToggle}
                  aria-expanded={moreRecsOpen}
                  onClick={() => setMoreRecsOpen(v => !v)}
                >
                  <span>{trf('其余 {0} 项', [extraRecs.length])}</span>
                  <ChevronDown size={14} aria-hidden="true" />
                </button>
              )}
            </div>
          </div>

          {moreRecsOpen && extraRecs.length > 0 && (
            <ul className={s.extraRecs}>
              {extraRecs.map(r => {
                const meta = RECOMMENDATION_META[r.task_type]
                return (
                  <li key={`${r.concept_id}-${r.task_type}`} className={s.extraRecRow}>
                    <div className={s.extraRecBody}>
                      <div className={s.extraRecHead}>
                        <button
                          type="button"
                          className={s.extraRecName}
                          onClick={() => navigate(`/graph?concept=${r.concept_id}`)}
                        >
                          {r.concept_name}
                        </button>
                        <Badge tone={meta.tone}>{meta.label}</Badge>
                        <span className={s.extraRecMeta}>
                          {trf('约 {0} 分钟', [r.estimated_minutes])} · {trf('掌握 {0}', [pct(r.mastery_estimate)])}
                        </span>
                      </div>
                      <p>{r.reason}</p>
                    </div>
                    <Button size="sm" variant="ghost" onClick={() => navigate(recommendationRoute(r))}>
                      {tr('去练')} <ArrowRight size={13} aria-hidden="true" />
                    </Button>
                  </li>
                )
              })}
            </ul>
          )}
        </section>
      ) : ov.pending > 0 ? (
        <section className={s.pendingBanner}>
          <span>{trf('有 {0} 个从资料抽出的概念待确认，确认后即可在星图与推荐中生效。', [ov.pending])}</span>
          <Button size="sm" variant="secondary" onClick={() => navigate('/graph?focus=pending')}>
            {tr('去星图确认')} <ArrowRight size={14} aria-hidden="true" />
          </Button>
        </section>
      ) : null}

      {/* Book-spine heatmap shelf */}
      {map.isLoading ? (
        <div className={s.skel}>
          <Skeleton height={116} radius={16} />
          <Skeleton height={116} radius={16} />
        </div>
      ) : map.isError ? (
        <Notice
          tone="danger"
          title={tr('章节数据没能加载')}
          actions={<Button size="sm" onClick={() => void map.refetch()}>{tr('重试')}</Button>}
        />
      ) : matrix.length === 0 ? (
        <div className={s.emptyCard}>
          <Empty
            align="start"
            icon={<Library />}
            title={tr('还没有章节掌握数据')}
            body={tr('在资料库里打开一份教材并开始学习，它的章节就会以热力书架的形式出现在这里，并随复习和练习逐格点亮。')}
            actions={
              <Button size="sm" variant="secondary" onClick={() => navigate('/materials')}>
                {tr('去资料库')}
              </Button>
            }
          />
        </div>
      ) : (
        <div className={s.shelf}>
          {matrix.map(m => {
            const totalConcepts = m.chapters.reduce((acc, c) => acc + (c.projection?.total_concepts ?? 0), 0)
            const observedConcepts = m.chapters.reduce((acc, c) => acc + (c.projection?.observed_concepts ?? 0), 0)
            const recentMissed = m.chapters.reduce((acc, c) => acc + (c.projection?.recent_missed_concepts ?? 0), 0)
            const coveragePct = totalConcepts > 0 ? Math.round((observedConcepts / totalConcepts) * 100) : null
            const avg = m.average
            const meterPct =
              avg ??
              (recentMissed > 0
                ? Math.max(18, Math.round((recentMissed / Math.max(1, totalConcepts)) * 100))
                : coveragePct ?? 0)
            const spineTone =
              avg != null
                ? avg >= 75 ? 'sage' : avg < 55 ? 'live' : 'amber'
                : recentMissed > 0
                  ? 'live'
                  : 'neutral'
            const isExpanded = !embedded || Boolean(expandedIds[m.id])
            const bookLevel: Level = avg != null ? (avg >= 85 ? 5 : avg >= 68 ? 4 : avg >= 45 ? 3 : avg >= 20 ? 2 : 1) : 0
            const bookStars = starRatingOf(avg, bookLevel, recentMissed)
            const unmasteredCount = m.chapters.filter(c => {
              const missed = c.projection?.recent_missed_concepts ?? 0
              return missed > 0 || (c.mastery != null && c.mastery < 60)
            }).length
            return (
              <article key={m.id} className={s.bookCard} data-expanded={isExpanded || undefined}>
                <header className={s.bookHead}>
                  <button
                    type="button"
                    className={s.bookToggle}
                    aria-expanded={isExpanded}
                    onClick={() => toggleBook(m.id)}
                  >
                    <div className={s.bookTitleGroup}>
                      <i className={s.bookSpine} data-tone={spineTone} aria-hidden="true" />
                      <BookOpen size={15} className={s.bookIcon} aria-hidden="true" />
                      <h3 className={s.bookTitle} title={m.title}>{m.title}</h3>
                      <span className={s.bookChapterBadge}>{trf('{0} 章', [m.chapters.length])}</span>
                    </div>
                    <div className={s.bookMeta}>
                      <MasteryStars
                        rating={bookStars}
                        label={trf('{0} 掌握度 {1}/5 星', [m.title, bookStars])}
                      />
                      {unmasteredCount > 0 && (
                        <span className={s.bookWeakTag}>
                          {trf('待巩固 {0}', [unmasteredCount])}
                        </span>
                      )}
                      {totalConcepts > 0 && (
                        <span>
                          {recentMissed > 0
                            ? trf('已测 {0}/{1} · 最近答错 {2}', [observedConcepts, totalConcepts, recentMissed])
                            : trf('已测 {0}/{1} 个知识点', [observedConcepts, totalConcepts])}
                        </span>
                      )}
                      <span className={s.bookMeter} aria-hidden="true">
                        <i data-tone={spineTone} style={{ width: `${meterPct}%` }} />
                      </span>
                      <strong className={s.bookAvg}>
                        {avg != null
                          ? trf('平均 {0}', [avg])
                          : recentMissed > 0
                            ? trf('最近答错 {0}', [recentMissed])
                            : observedConcepts > 0
                              ? tr('证据积累中')
                              : tr('待验证')}
                      </strong>
                      <ChevronDown
                        size={15}
                        className={s.bookChevron}
                        data-open={isExpanded || undefined}
                        aria-hidden="true"
                      />
                    </div>
                  </button>
                </header>

                {isExpanded && (
                <div className={s.chaptersGrid}>
                  {m.chapters.map((c, idx) => {
                    const score = c.mastery
                    const obs = c.projection?.observed_concepts ?? 0
                    const tot = c.projection?.total_concepts ?? 0
                    const missed = c.projection?.recent_missed_concepts ?? 0
                    const ratioPct = tot > 0 ? Math.round((obs / tot) * 100) : 0
                    const effectivePct = score ?? (missed > 0 ? 18 : ratioPct)
                    const tileTone =
                      score != null
                        ? c.level >= 4 ? 'solid' : c.level <= 2 ? 'weak' : 'mid'
                        : missed > 0
                          ? 'weak'
                          : 'unverified'
                    const effectiveLevel: Level =
                      score != null
                        ? c.level
                        : missed > 0
                          ? 1
                          : 0
                    const tileAriaLabel =
                      score != null
                        ? `${c.title}：${score}，${tr(LEVEL_LABEL[c.level])}${missed > 0 ? `，${trf('最近答错 {0} 项', [missed])}` : ''}`
                        : missed > 0
                          ? trf('{0}：已测 {1}/{2}，最近答错 {3} 项，尚未掌握', [c.title, obs, tot, missed])
                          : obs > 0
                            ? trf('{0}：已测 {1}/{2}，证据积累中，暂未评定掌握度', [c.title, obs, tot])
                            : `${c.title}：${tr('待验证')}，${tr(LEVEL_LABEL[0])}`
                    return (
                      <div key={c.id} className={s.chapterTileWrap} data-tone={tileTone}>
                        <button
                          type="button"
                          className={s.chapterTile}
                          data-level={effectiveLevel}
                          data-tone={tileTone}
                          style={{ '--c': levelColor(effectiveLevel) } as CSSProperties}
                          aria-label={tileAriaLabel}
                          title={
                            c.projection
                              ? missed > 0
                                ? trf('已测 {0}/{1} 个知识点（最近答错 {2} 项）；概念置信度 {3}%；做题 {4}，复习 {5}，应用 {6}，讲解 {7}', [
                                    c.projection.observed_concepts,
                                    c.projection.total_concepts,
                                    missed,
                                    pct(c.projection.confidence * 100),
                                    c.projection.source_counts.quiz,
                                    c.projection.source_counts.review,
                                    c.projection.source_counts.application,
                                    c.projection.source_counts.explanation,
                                  ])
                                : trf('已测 {0}/{1} 个知识点；概念置信度 {2}%；做题 {3}，复习 {4}，应用 {5}，讲解 {6}', [
                                    c.projection.observed_concepts,
                                    c.projection.total_concepts,
                                    pct(c.projection.confidence * 100),
                                    c.projection.source_counts.quiz,
                                    c.projection.source_counts.review,
                                    c.projection.source_counts.application,
                                    c.projection.source_counts.explanation,
                                  ])
                              : undefined
                          }
                          onClick={() =>
                            navigate(
                              `/?${new URLSearchParams({
                                ask: `我想巩固「${c.title}」这一章，先用 3 个问题摸摸我的底。`,
                                context: m.title,
                              })}`,
                            )
                          }
                        >
                          <span className={s.chapterTop}>
                            <span className={s.chapterNo}>Ch.{String(idx + 1).padStart(2, '0')}</span>
                            <span className={s.chapterScoreGroup}>
                              <MasteryStars
                                rating={starRatingOf(score, effectiveLevel, missed)}
                                label={trf('{0} {1}/5 星', [c.title, starRatingOf(score, effectiveLevel, missed)])}
                              />
                              <span className={s.chapterScore} data-tone={tileTone}>
                                {score != null
                                  ? `${score}`
                                  : missed > 0
                                    ? trf('答错 {0}', [missed])
                                    : obs > 0
                                      ? `${obs}/${tot}`
                                      : tr('待验证')}
                              </span>
                            </span>
                          </span>
                          <span className={s.chapterName}>{c.title}</span>
                          <span className={s.chapterBar} aria-hidden="true">
                            <i style={{ width: `${effectivePct}%` }} />
                          </span>
                          <span className={s.chapterFoot}>
                            <span>
                              {score != null
                                ? missed > 0
                                  ? trf('{0} · 最近答错 {1}', [tr(LEVEL_LABEL[c.level]), missed])
                                  : tr(LEVEL_LABEL[c.level])
                                : missed > 0
                                  ? trf('已测 {0} · 最近答错 {1}', [obs, missed])
                                  : obs > 0
                                    ? trf('已测 {0} · 证据积累中', [obs])
                                    : tr('点击让教练摸底')}
                            </span>
                            {c.projection && (
                              <small>{obs}/{tot}</small>
                            )}
                          </span>
                        </button>
                        <button
                          type="button"
                          className={s.chapterFocusBtn}
                          title={tr('带这一章去专注')}
                          aria-label={trf('带「{0}」去专注', [c.title])}
                          onClick={() => navigate(`/pomodoro?focus_title=${encodeURIComponent(c.title)}&quick=25`)}
                        >
                          <Timer size={12} aria-hidden="true" />
                        </button>
                      </div>
                    )
                  })}
                </div>
                )}
              </article>
            )
          })}
        </div>
      )}
    </div>
  )
}
