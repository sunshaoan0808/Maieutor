import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  ArrowRight,
  ArrowUpRight,
  Ban,
  Brain,
  Check,
  Clock,
  Compass,
  Copy,
  Download,
  Eye,
  Info,
  Loader2,
  MessageSquareText,
  Pencil,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldAlert,
  Sparkles,
  Terminal,
  X,
} from 'lucide-react'
import { tr, trf } from '../../i18n'
import { shortDate } from '../../lib/dates'
import { usePageChrome } from '../../app/shell/shellStore'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  exportLearnerDnaSkill,
  getLearnerDna,
  refreshLearnerDna,
  revertLearnerDna,
  updateLearnerDna,
  type LearnerDnaResponse,
} from '../../services/memoryApi'
import { Button, Dialog, Drawer, Skeleton, toast } from '../../ui'
import { DnaSignatureVisual } from './DnaSignatureVisual'
import { CoachPromptInspector } from './CoachPromptInspector'
import s from './learnerDnaPage.module.css'

/**
 * Split absorption_style into a commanding opening thesis and supporting prose
 * when the text naturally contains a colon or multi-sentence structure.
 */
function splitEditorialThesis(text: string): { headline: string; rest: string | null } {
  const clean = (text || '').trim()
  if (!clean) return { headline: '', rest: null }

  const colonIdx = clean.search(/[：:]/)
  if (colonIdx >= 8 && colonIdx <= 44 && colonIdx < clean.length - 12) {
    return {
      headline: clean.slice(0, colonIdx).trim(),
      rest: clean.slice(colonIdx + 1).trim(),
    }
  }

  const periodIdx = clean.indexOf('。')
  if (periodIdx >= 12 && periodIdx <= 58 && periodIdx < clean.length - 12) {
    return {
      headline: clean.slice(0, periodIdx + 1).trim(),
      rest: clean.slice(periodIdx + 1).trim(),
    }
  }

  return { headline: clean, rest: null }
}

/**
 * Split a blind-spot pattern into a scannable bold diagnosis + calmer detail.
 */
function splitDiagnosis(text: string): { lead: string | null; sep: string; body: string } {
  const clean = (text || '').trim()
  const colonIdx = clean.search(/[：:]/)
  if (colonIdx >= 4 && colonIdx <= 30 && colonIdx < clean.length - 4) {
    return {
      lead: clean.slice(0, colonIdx).trim(),
      sep: '：',
      body: clean.slice(colonIdx + 1).trim(),
    }
  }
  const parenIdx = clean.search(/[（(]/)
  if (parenIdx >= 6 && parenIdx <= 30 && parenIdx < clean.length - 6) {
    return {
      lead: clean.slice(0, parenIdx).trim(),
      sep: '',
      body: clean.slice(parenIdx).trim(),
    }
  }
  return { lead: null, sep: '', body: clean }
}

export function LearnerDnaPage() {
  usePageChrome({ title: '学习 DNA' })
  const navigate = useNavigate()
  const qc = useQueryClient()

  const [editOpen, setEditOpen] = useState(false)
  const [promptOpen, setPromptOpen] = useState(false)
  const [copiedPrompt, setCopiedPrompt] = useState(false)
  const [saving, setSaving] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [reverting, setReverting] = useState(false)
  const [exporting, setExporting] = useState(false)

  const [draftAbsorption, setDraftAbsorption] = useState('')
  const [draftTone, setDraftTone] = useState('')
  const [draftAvoid, setDraftAvoid] = useState('')
  const [draftVisual, setDraftVisual] = useState('')
  const [draftRhythm, setDraftRhythm] = useState('')

  const query = useQuery<LearnerDnaResponse>({
    queryKey: ['memory', 'learner-dna'],
    queryFn: () => getLearnerDna(),
    staleTime: 15_000,
    refetchInterval: q => {
      const status = q.state.data?.job_status
      return status === 'pending' || status === 'running' ? 4000 : false
    },
  })

  const data = query.data
  const jobStatus = data?.job_status ?? 'idle'
  const isActive = jobStatus === 'pending' || jobStatus === 'running'
  const item = data?.item
  const dna = item?.dna
  const turnCount = data?.turn_count ?? item?.source_turn_count ?? 0
  const minTurns = data?.min_turns ?? 8

  const openEditDialog = () => {
    if (!dna) return
    setDraftAbsorption(dna.absorption_style ?? '')
    setDraftTone(dna.voice_and_boundaries?.preferred_tone ?? '')
    setDraftAvoid((dna.voice_and_boundaries?.avoid ?? []).join('；'))
    setDraftVisual(dna.voice_and_boundaries?.visual_preference ?? '')
    setDraftRhythm(dna.study_rhythm ?? '')
    setEditOpen(true)
  }

  const handleSave = async () => {
    if (saving) return
    setSaving(true)
    try {
      const avoid = draftAvoid
        .split(/[；;\n]+/)
        .map(v => v.trim())
        .filter(Boolean)
      const next = await updateLearnerDna({
        absorption_style: draftAbsorption.trim(),
        voice_and_boundaries: {
          preferred_tone: draftTone.trim(),
          avoid,
          visual_preference: draftVisual.trim(),
        },
        study_rhythm: draftRhythm.trim(),
      })
      qc.setQueryData(['memory', 'learner-dna'], next)
      setEditOpen(false)
      toast.success(tr('已更新你的学习 DNA，将自动作用于后续对话'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('更新学习 DNA 失败')))
    } finally {
      setSaving(false)
    }
  }

  const handleRevert = async () => {
    if (reverting) return
    setReverting(true)
    try {
      const next = await revertLearnerDna()
      qc.setQueryData(['memory', 'learner-dna'], next)
      toast.success(tr('已撤回到上一版学习 DNA'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('撤回学习 DNA 失败')))
    } finally {
      setReverting(false)
    }
  }

  const handleRefresh = async () => {
    if (refreshing || isActive) return
    setRefreshing(true)
    try {
      const next = await refreshLearnerDna()
      qc.setQueryData(['memory', 'learner-dna'], next)
      toast.info(tr('已加入后台提纯队列，通常十几秒内完成并自动刷新'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发学习 DNA 刷新失败')))
    } finally {
      setRefreshing(false)
    }
  }

  const handleExport = async () => {
    if (exporting) return
    setExporting(true)
    try {
      const file = await exportLearnerDnaSkill()
      toast.success(tr('已导出个人学习 DNA (SKILL.md)'), { description: file })
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('导出学习 DNA 失败，请稍后重试')))
    } finally {
      setExporting(false)
    }
  }

  const handleCopyPrompt = async () => {
    const prompt = item?.rendered_prompt?.trim()
    if (!prompt) return
    try {
      await navigator.clipboard.writeText(prompt)
      setCopiedPrompt(true)
      toast.success(tr('已复制教练系统指令'))
      window.setTimeout(() => setCopiedPrompt(false), 1800)
    } catch {
      toast.error(tr('复制失败，请手动选中复制'))
    }
  }

  const handleDrillBlindSpot = (pattern: string, scope?: string) => {
    const { lead } = splitDiagnosis(pattern)
    const focus = lead || pattern.slice(0, 48)
    const scopeHint = scope ? `（领域：${scope}）` : ''
    const draft = `请针对我近期反复踩坑的盲区「${focus}」${scopeHint}，先用 1 个直观反例帮我厘清边界，再出 1 道有陷阱的小题考考我。`
    navigate(`/?draft=${encodeURIComponent(draft)}`)
  }

  // Loading state
  if (query.isLoading) {
    return (
      <div className={s.page}>
        <header className={s.pageHeader}>
          <div>
            <h1 className={s.pageTitle}>{tr('学习 DNA')}</h1>
            <p className={s.pageSubtitle}>{tr('教练从你的深度对话、错题与复测中沉淀出的专属认知档案')}</p>
          </div>
        </header>
        <div className={s.skeletonStack} aria-busy="true" aria-label={tr('正在加载学习 DNA')}>
          <Skeleton height={240} radius={16} />
          <div className={s.skeletonRow}>
            <Skeleton height={180} radius={14} />
            <Skeleton height={180} radius={14} />
          </div>
        </div>
      </div>
    )
  }

  // Background first-time distillation state (Option A: zero manual trigger buttons)
  if ((!data?.ready || !dna) && isActive) {
    return (
      <div className={s.page}>
        <header className={s.pageHeader}>
          <div>
            <h1 className={s.pageTitle}>{tr('学习 DNA')}</h1>
            <p className={s.pageSubtitle}>{tr('教练从你的深度对话、错题与复测中沉淀出的专属认知档案')}</p>
          </div>
        </header>

        <section className={s.emptyPlate} data-mode="distilling" aria-live="polite">
          <div className={s.emptyVisualWrap}>
            <DnaSignatureVisual
              seedText={`distilling-${turnCount}`}
              avoidCount={2}
              blindSpotCount={2}
              shiftCount={1}
              distilling
              className={s.emptySvg}
            />
          </div>
          <div className={s.emptyCopy}>
            <span className={s.liveBadge} data-tone="active">
              <Loader2 size={12} strokeWidth={1.7} className={s.spin} aria-hidden />
              <span>{jobStatus === 'running' ? tr('后台提纯中…') : tr('已进入提纯队列')}</span>
            </span>
            <h2 className={s.emptyHeading}>{tr('正在为你生成第一版学习 DNA')}</h2>
            <p className={s.emptyLead}>
              {tr('系统正在综合你近期的对话偏好、错题盲区与复测表现，提炼专属认知说明书。通常十几秒内自动呈现，你可以先继续学习。')}
            </p>
            <div className={s.emptyActions}>
              <Button variant="secondary" onClick={() => navigate('/')}>
                {tr('继续和教练学习')}
              </Button>
              <Link to="/memory" className={s.subtleLink}>
                {tr('查看原始长期记忆')}
                <ArrowUpRight size={13} strokeWidth={1.5} aria-hidden />
              </Link>
            </div>
          </div>
        </section>
      </div>
    )
  }

  // Below evidence threshold (Option A: calm progress meter, NEVER show manual AI distill button)
  if (!data?.ready || !dna) {
    const progressPct = Math.min(100, Math.round((turnCount / Math.max(1, minTurns)) * 100))
    return (
      <div className={s.page}>
        <header className={s.pageHeader}>
          <div>
            <h1 className={s.pageTitle}>{tr('学习 DNA')}</h1>
            <p className={s.pageSubtitle}>{tr('教练从你的深度对话、错题与复测中沉淀出的专属认知档案')}</p>
          </div>
        </header>

        <section className={s.emptyPlate} data-mode="collecting">
          <div className={s.emptyVisualWrap}>
            <DnaSignatureVisual
              seedText={`collecting-${turnCount}`}
              avoidCount={1}
              blindSpotCount={1}
              shiftCount={1}
              dormant
              className={s.emptySvg}
            />
          </div>
          <div className={s.emptyCopy}>
            <h2 className={s.emptyHeading}>{tr('你的学习 DNA 正在成形')}</h2>
            <p className={s.emptyLead}>
              {trf(
                '为了避免凭寥寥几句话草率贴标签，教练会在累计至少 {0} 轮真实对话与练习后，自动为你提纯认知吸收方式、避坑红线、高频盲区与思维升级路径。',
                [minTurns],
              )}
            </p>
            <div className={s.progressBlock} aria-label={tr('信号采集进度')}>
              <div className={s.progressHeader}>
                <span>{tr('有效互动信号')}</span>
                <span className={s.progressNum}>
                  {turnCount} / {minTurns} {tr('轮')}
                </span>
              </div>
              <div className={s.progressTrack}>
                <div className={s.progressFill} style={{ width: `${progressPct}%` }} />
              </div>
            </div>
            <div className={s.emptyActions}>
              <Button variant="primary" onClick={() => navigate('/')}>
                {tr('去和教练聊聊')}
              </Button>
              <Link to="/memory" className={s.subtleLink}>
                {tr('前往长期记忆')}
                <ArrowUpRight size={13} strokeWidth={1.5} aria-hidden />
              </Link>
            </div>
          </div>
        </section>
      </div>
    )
  }

  // Ready flagship dossier view
  const versionNum = item?.version ?? dna.version ?? 1
  const { headline: thesisHeadline, rest: thesisRest } = splitEditorialThesis(dna.absorption_style ?? '')
  const preferredTone = dna.voice_and_boundaries?.preferred_tone?.trim() || ''
  const avoidList = (dna.voice_and_boundaries?.avoid ?? []).filter(v => v && v.trim())
  const visualPref = dna.voice_and_boundaries?.visual_preference?.trim() || ''
  const studyRhythm = dna.study_rhythm?.trim() || ''
  const blindSpots = dna.recurring_blind_spots ?? []
  const mentalModelShifts = dna.mental_model_shifts ?? []
  const calibrationShots = dna.calibration_shots ?? []
  const honestLimits = (dna.honest_limits ?? []).filter(v => v && v.trim())
  const memoryCount = item?.memory_count ?? 0
  const updatedLabel = item?.updated_at ? shortDate(item.updated_at) : null
  const renderedPrompt = item?.rendered_prompt?.trim() || ''

  const hasBentoRow = Boolean(preferredTone || visualPref || studyRhythm || avoidList.length > 0)

  return (
    <div className={s.page}>
      {/* Top editorial page header */}
      <header className={s.pageHeader}>
        <div className={s.headerLeft}>
          <h1 className={s.pageTitle}>{tr('学习 DNA')}</h1>
          <p className={s.pageSubtitle}>
            {tr('教练每次开口前都会先读这份档案——顺着你的节奏讲透，避开你反感的讲法，并悄悄帮你补齐盲区。')}
          </p>
        </div>
        <div className={s.headerActions}>
          <Button size="sm" variant="secondary" icon={<Pencil />} onClick={openEditDialog}>
            {tr('微调档案')}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            icon={<Download />}
            loading={exporting}
            onClick={() => void handleExport()}
          >
            {tr('导出 SKILL.md')}
          </Button>
          {item?.can_revert && (
            <Button
              size="sm"
              variant="ghost"
              icon={<RotateCcw />}
              loading={reverting}
              onClick={() => void handleRevert()}
            >
              {tr('撤回上一版')}
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            icon={<RefreshCw />}
            loading={refreshing}
            disabled={isActive}
            onClick={() => void handleRefresh()}
          >
            {tr('重新提纯')}
          </Button>
        </div>
      </header>

      {/* Hero Spread: Warm-Paper Thesis (Left) + Obsidian Cognitive Specimen Plate (Right) */}
      <section className={s.heroSpread} aria-label={tr('核心认知吸收方式')}>
        <article className={s.thesisSheet}>
          <span className={s.quoteWatermark} aria-hidden>“</span>
          <div className={s.thesisTop}>
            <span className={s.liveBadge} data-tone={isActive ? 'active' : 'ready'}>
              <i className={s.liveDot} aria-hidden />
              <span>
                {isActive
                  ? jobStatus === 'running'
                    ? tr('后台重新提纯中…')
                    : tr('排队提纯中…')
                  : `v${versionNum} · ${tr('已自动注入教练')}`}
              </span>
            </span>
            {updatedLabel && (
              <span className={s.updatedStamp}>{trf('更新于 {0}', [updatedLabel])}</span>
            )}
          </div>

          <div className={s.thesisBody}>
            <span className={s.thesisTag}>{tr('认知吸收方式')}</span>
            <h2 className={s.thesisHeadline}>{thesisHeadline}</h2>
            {thesisRest && <p className={s.thesisProse}>{thesisRest}</p>}
          </div>
        </article>

        <aside className={s.specimenPlate} aria-label={tr('专属认知标本卡')}>
          <div className={s.specimenVisualArea}>
            <DnaSignatureVisual
              seedText={`${dna.absorption_style}-${versionNum}-${avoidList.length}-${blindSpots.length}`}
              avoidCount={avoidList.length}
              blindSpotCount={blindSpots.length}
              shiftCount={mentalModelShifts.length}
              distilling={isActive}
              className={s.specimenSvg}
            />
          </div>

          <dl className={s.specimenMetrics}>
            <div className={s.metricCell}>
              <dt>{tr('沉淀互动')}</dt>
              <dd>{turnCount > 0 ? `${turnCount} 轮` : `v${versionNum}`}</dd>
            </div>
            <div className={s.metricCell}>
              <dt>{tr('避坑红线')}</dt>
              <dd>{avoidList.length} 条</dd>
            </div>
            <div className={s.metricCell}>
              <dt>{mentalModelShifts.length > 0 ? tr('思维拓宽') : tr('高频盲区')}</dt>
              <dd>{mentalModelShifts.length > 0 ? `${mentalModelShifts.length} 项` : `${blindSpots.length} 项`}</dd>
            </div>
          </dl>

          {renderedPrompt && (
            <button
              type="button"
              className={s.inspectPromptBtn}
              onClick={() => setPromptOpen(true)}
            >
              <span className={s.inspectPromptLeft}>
                <Terminal size={13} strokeWidth={1.5} aria-hidden />
                <span>{tr('查看教练看到的真实指令')}</span>
              </span>
              <ArrowUpRight size={13.5} strokeWidth={1.5} aria-hidden />
            </button>
          )}
        </aside>
      </section>

      {/* Section 2: Balanced Collaborative Bento Pair (Voice Profile + Avoidance Guardrails) */}
      {hasBentoRow && (
        <section
          className={s.bentoPair}
          data-single={avoidList.length === 0 ? 'true' : undefined}
          aria-label={tr('沟通基调与教练避坑红线')}
        >
          <article className={s.voiceCard}>
            <div className={s.voiceCardTop}>
              {preferredTone && (
                <div className={s.voiceBlock}>
                  <h2 className={s.sectionTitle}>
                    <MessageSquareText size={15} strokeWidth={1.5} aria-hidden />
                    <span>{tr('沟通基调')}</span>
                  </h2>
                  <p className={s.cardProse}>{preferredTone}</p>
                </div>
              )}

              {(visualPref || studyRhythm) && (
                <div className={s.voiceSubMeta}>
                  {visualPref && (
                    <div className={s.subMetaRow}>
                      <span className={s.subMetaKey}>
                        <Eye size={13} strokeWidth={1.5} aria-hidden />
                        <span>{tr('呈现偏好')}</span>
                        <em className={s.subMetaNote}>{tr('复测自动屏蔽')}</em>
                      </span>
                      <p className={s.subMetaVal}>{visualPref}</p>
                    </div>
                  )}
                  {studyRhythm && (
                    <div className={s.subMetaRow}>
                      <span className={s.subMetaKey}>
                        <Clock size={13} strokeWidth={1.5} aria-hidden />
                        <span>{tr('学习节奏参考')}</span>
                      </span>
                      <p className={s.subMetaVal}>{studyRhythm}</p>
                    </div>
                  )}
                </div>
              )}
            </div>

            <footer className={s.voiceCardFoot}>
              <div className={s.provenanceInfo}>
                <Brain size={13.5} strokeWidth={1.5} aria-hidden />
                <span>
                  {memoryCount > 0
                    ? trf('综合 {0} 条长期记忆与对话信号提纯', [memoryCount])
                    : tr('随日常对话、错题与复测自动演化')}
                </span>
              </div>
              <Link to="/memory" className={s.memoryLink}>
                <span>{tr('查看原始长期记忆')}</span>
                <ArrowUpRight size={13} strokeWidth={1.5} aria-hidden />
              </Link>
            </footer>
          </article>

          {avoidList.length > 0 && (
            <article className={s.avoidCard}>
              <div className={s.cardHeaderRow}>
                <h2 className={s.sectionTitle} data-tone="warning">
                  <ShieldAlert size={15} strokeWidth={1.5} aria-hidden />
                  <span>{tr('教练避坑红线')}</span>
                </h2>
                <span className={s.countChip}>{trf('{0} 条主动回避', [avoidList.length])}</span>
              </div>
              <ul className={s.avoidList}>
                {avoidList.map((entry, idx) => (
                  <li key={idx} className={s.avoidRow}>
                    <Ban size={13} strokeWidth={1.6} className={s.avoidIcon} aria-hidden />
                    <span>{entry}</span>
                  </li>
                ))}
              </ul>
            </article>
          )}
        </section>
      )}

      {/* Section 3: Interactive Recurring Blind-Spot Diagnostic Cards */}
      {blindSpots.length > 0 && (
        <section className={s.sectionBlock} aria-label={tr('近期反复踩坑盲区')}>
          <div className={s.sectionHead}>
            <div>
              <h2 className={s.sectionTitle}>
                <AlertCircle size={15.5} strokeWidth={1.5} aria-hidden />
                <span>{tr('近期反复踩坑盲区')}</span>
              </h2>
              <p className={s.sectionDesc}>
                {tr('从错题、追问纠偏与测验失分中归纳出的高频卡点；下一章备课与讲解会自动绕坑拆解。')}
              </p>
            </div>
            <span className={s.countChip}>{trf('{0} 项观察模式', [blindSpots.length])}</span>
          </div>

          <div className={s.blindGrid}>
            {blindSpots.map((spot, idx) => {
              const { lead, sep, body } = splitDiagnosis(spot.pattern)
              const count = spot.evidence_count ?? 1
              const filledDots = Math.min(5, Math.max(1, count))
              return (
                <article key={idx} className={s.blindCard}>
                  <div className={s.blindTop}>
                    {spot.scope ? (
                      <span className={s.scopeBadge}>{spot.scope}</span>
                    ) : (
                      <span className={s.scopeBadge}>{tr('通用学习模式')}</span>
                    )}
                    {count > 1 && (
                      <span
                        className={s.freqMeter}
                        title={trf('已在多轮互动中观察到 {0} 次', [count])}
                      >
                        <span className={s.freqDots} aria-hidden>
                          {[0, 1, 2, 3, 4].map(d => (
                            <i key={d} className={s.freqDot} data-on={d < filledDots ? 'true' : undefined} />
                          ))}
                        </span>
                        <span>{trf('出现 {0} 次', [count])}</span>
                      </span>
                    )}
                  </div>

                  <p className={s.blindText}>
                    {lead && (
                      <strong className={s.blindLead}>
                        {lead}
                        {sep}
                      </strong>
                    )}
                    <span>{body}</span>
                  </p>

                  <div className={s.blindFooter}>
                    <button
                      type="button"
                      className={s.drillBtn}
                      onClick={() => handleDrillBlindSpot(spot.pattern, spot.scope)}
                    >
                      <Sparkles size={12.5} strokeWidth={1.5} aria-hidden />
                      <span>{tr('针对此盲区向教练练一轮')}</span>
                      <ArrowRight size={12.5} strokeWidth={1.5} aria-hidden />
                    </button>
                  </div>
                </article>
              )
            })}
          </div>
        </section>
      )}

      {/* Section 4: Subtle Mental-Model Evolution Pathways */}
      {mentalModelShifts.length > 0 && (
        <section className={s.sectionBlock} aria-label={tr('思维模型潜移默化升级')}>
          <div className={s.sectionHead}>
            <div>
              <h2 className={s.sectionTitle} data-tone="plum">
                <Compass size={15.5} strokeWidth={1.5} aria-hidden />
                <span>{tr('思维模型潜移默化升级')}</span>
              </h2>
              <p className={s.sectionDesc}>
                {tr('教练会先顺应你的自然理解方式，再借边界反例与对比场景温和帮你打破思维定式。')}
              </p>
            </div>
          </div>

          <div className={s.shiftGrid}>
            {mentalModelShifts.map((shift, idx) => (
              <article key={idx} className={s.shiftCard}>
                {shift.scope && <span className={s.shiftScope}>{shift.scope}</span>}
                <div className={s.shiftTracks}>
                  <div className={s.shiftFrom}>
                    <span className={s.trackLabel}>{tr('观察到的固有路径')}</span>
                    <p>{shift.current_habit}</p>
                  </div>
                  <div className={s.shiftBridge} aria-hidden>
                    <ArrowRight size={14} strokeWidth={1.7} />
                  </div>
                  <div className={s.shiftTo}>
                    <span className={s.trackLabel} data-tone="plum">{tr('潜移默化拓宽方向')}</span>
                    <p>{shift.gentle_shift}</p>
                  </div>
                </div>
              </article>
            ))}
          </div>
        </section>
      )}

      {/* Section 5: Calibration micro-examples (when present) */}
      {calibrationShots.length > 0 && (
        <section className={s.sectionBlock} aria-label={tr('真实讲解校准样本')}>
          <div className={s.sectionHead}>
            <h2 className={s.sectionTitle}>
              <Sparkles size={15} strokeWidth={1.5} aria-hidden />
              <span>{tr('真实讲解校准样本')}</span>
            </h2>
          </div>
          <div className={s.shotList}>
            {calibrationShots.map((shot, idx) => (
              <article key={idx} className={s.shotRow}>
                <div className={s.shotPane} data-tone="good">
                  <span className={s.shotBadge} data-tone="good">{tr('这样讲有效')}</span>
                  <p>{shot.good_example}</p>
                </div>
                {shot.bad_example && (
                  <div className={s.shotPane} data-tone="bad">
                    <span className={s.shotBadge} data-tone="bad">{tr('避免这样讲')}</span>
                    <p>{shot.bad_example}</p>
                  </div>
                )}
              </article>
            ))}
          </div>
        </section>
      )}

      {/* Quiet Archival Footer: Honest Limits */}
      {honestLimits.length > 0 && (
        <footer className={s.limitsFooter}>
          <Info size={13.5} strokeWidth={1.5} className={s.limitsIcon} aria-hidden />
          <div className={s.limitsBody}>
            <span className={s.limitsLabel}>{tr('诚实边界')}</span>
            <span className={s.limitsText}>{honestLimits.join(' · ')}</span>
          </div>
        </footer>
      )}

      {/* Edit Dossier Dialog */}
      <Dialog
        open={editOpen}
        onOpenChange={setEditOpen}
        title={tr('微调我的学习 DNA')}
        description={tr('手动修改后立即生效并记录新版本，随时支持撤回上一版。')}
        width={40}
        footer={
          <div className={s.dialogActions}>
            <Button size="sm" variant="ghost" icon={<X />} onClick={() => setEditOpen(false)}>
              {tr('取消')}
            </Button>
            <Button size="sm" variant="primary" icon={<Save />} loading={saving} onClick={() => void handleSave()}>
              {tr('保存修改')}
            </Button>
          </div>
        }
      >
        <div className={s.editForm}>
          <div className={s.field}>
            <label htmlFor="dna-edit-absorption">{tr('认知吸收方式')}</label>
            <textarea
              id="dna-edit-absorption"
              className={s.textarea}
              rows={4}
              value={draftAbsorption}
              onChange={e => setDraftAbsorption(e.target.value)}
            />
          </div>
          <div className={s.fieldGrid}>
            <div className={s.field}>
              <label htmlFor="dna-edit-tone">{tr('沟通基调')}</label>
              <input
                id="dna-edit-tone"
                className={s.input}
                value={draftTone}
                onChange={e => setDraftTone(e.target.value)}
              />
            </div>
            <div className={s.field}>
              <label htmlFor="dna-edit-rhythm">{tr('学习节奏参考')}</label>
              <input
                id="dna-edit-rhythm"
                className={s.input}
                value={draftRhythm}
                onChange={e => setDraftRhythm(e.target.value)}
              />
            </div>
          </div>
          <div className={s.field}>
            <label htmlFor="dna-edit-avoid">{tr('教练避坑红线（用分号分隔）')}</label>
            <textarea
              id="dna-edit-avoid"
              className={s.textarea}
              rows={3}
              value={draftAvoid}
              onChange={e => setDraftAvoid(e.target.value)}
            />
          </div>
          <div className={s.field}>
            <label htmlFor="dna-edit-visual">{tr('呈现偏好（复测时自动屏蔽）')}</label>
            <input
              id="dna-edit-visual"
              className={s.input}
              value={draftVisual}
              onChange={e => setDraftVisual(e.target.value)}
            />
          </div>
        </div>
      </Dialog>

      {/* Rendered Coach Prompt Drawer */}
      <Drawer
        open={promptOpen}
        onOpenChange={setPromptOpen}
        title={tr('教练看到的真实指令')}
        description={tr('以下是系统根据你的学习 DNA 自动拼装并注入主教练、备课与测验的上下文摘要。')}
        width={38}
        footer={
          <div className={s.dialogActions}>
            <Button
              size="sm"
              variant="secondary"
              icon={copiedPrompt ? <Check /> : <Copy />}
              onClick={() => void handleCopyPrompt()}
            >
              {copiedPrompt ? tr('已复制') : tr('复制原始指令')}
            </Button>
          </div>
        }
      >
        <CoachPromptInspector prompt={renderedPrompt} />
      </Drawer>
    </div>
  )
}
