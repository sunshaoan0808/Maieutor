import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarRange, ChevronDown, Gauge, Library, ListChecks, RefreshCw, Route, Shuffle, SlidersHorizontal, Sparkles } from 'lucide-react'
import {
  Badge,
  Button,
  Dialog,
  Empty,
  Menu,
  Notice,
  Page,
  PageHeader,
  Popover,
  PopoverClose,
  ProgressBar,
  RadioCards,
  Skeleton,
  Slider,
  Switch,
  toast,
} from '../../ui'
import {
  adaptiveReplan,
  analyzeMaterialForProgress,
  generate7DayPlan,
  generateTrainingTasks,
  getMaterialLearningPlan,
  getProgressEngine,
  setMaterialClassification,
  type ProgressMaterialItem,
} from '../../services/learningApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { syncEngine } from '../../sync/SyncEngine'
import { usePageChrome } from '../../app/shell/shellStore'
import { qk } from '../../app/queryClient'
import {
  DEFAULT_WEIGHTS,
  METRICS,
  PRIORITY_META,
  REPLAN_MODES,
  SOURCE_LABEL,
  WEIGHT_FIELDS,
  chaptersOf,
  normalizeWeights,
  pct,
  sameWeights,
  type ReplanMode,
  type Weights,
} from './progressModel'
import s from './progress.module.css'

type MaterialPlan = Awaited<ReturnType<typeof getMaterialLearningPlan>>
type ReplanResult = Awaited<ReturnType<typeof adaptiveReplan>>

/** Tasks were written on the server: pull them into the offline store and today's lists. */
function useTasksWritten() {
  const qc = useQueryClient()
  return () => {
    void syncEngine.syncAll()
    void qc.invalidateQueries({ queryKey: qk.goals })
    void qc.invalidateQueries({ queryKey: qk.dashboard })
  }
}

export function ProgressPage() {
  const navigate = useNavigate()
  const [includeAll, setIncludeAll] = useState(false)
  const [weights, setWeights] = useState<Weights>(DEFAULT_WEIGHTS)
  const [draft, setDraft] = useState<Weights>(DEFAULT_WEIGHTS)
  const [replanFor, setReplanFor] = useState<ProgressMaterialItem | null>(null)

  const engine = useQuery({
    queryKey: ['learning', 'progress-engine', includeAll, weights],
    queryFn: () => getProgressEngine(includeAll, weights),
    placeholderData: prev => prev,
  })

  usePageChrome({ title: '进度引擎' })

  const data = engine.data
  const materials = data?.materials ?? []

  const applyWeights = () => setWeights(draft)

  return (
    <Page width="wide">
      <PageHeader
        kicker={
          <>
            <Gauge aria-hidden />
            资料进度
          </>
        }
        title="进度引擎"
        lead="把章节掌握、做题、错题修复和输出质量按权重合成一份资料的进度，看清每本教材学到了哪里、下一步补什么。"
        actions={
          <>
            <label className={s.toggle}>
              <Switch checked={includeAll} onCheckedChange={setIncludeAll} ariaLabel="包含非教材资料" />
              包含非教材
            </label>
            <Button variant="ghost" icon={<RefreshCw />} loading={engine.isFetching && !engine.isLoading} onClick={() => void engine.refetch()}>
              刷新
            </Button>
          </>
        }
      />

      <section className={s.summary} aria-label="总进度">
        <div className={s.total}>
          <span className={s.totalLabel}>总进度</span>
          {engine.isLoading ? (
            <Skeleton width="6rem" height={36} />
          ) : (
            <span className={s.totalValue}>
              {pct(data?.total_progress)}
              <small>%</small>
            </span>
          )}
          <ProgressBar value={pct(data?.total_progress) / 100} color="var(--mx-m5)" label="总进度" className={s.totalBar} />
          <span className={s.totalFoot}>{data ? `${data.material_count} 份资料参与计算` : ' '}</span>
        </div>

        <div className={s.weights}>
          <div className={s.weightsHead}>
            <span className={s.weightsTitle}>权重</span>
            <Popover
              width="20rem"
              align="end"
              onOpenChange={open => open && setDraft(weights)}
              trigger={
                <Button size="sm" variant="ghost" icon={<SlidersHorizontal />}>
                  调整
                </Button>
              }
            >
              <WeightEditor draft={draft} onChange={setDraft} onApply={applyWeights} dirty={!sameWeights(draft, weights)} />
            </Popover>
          </div>
          <ul className={s.weightList}>
            {WEIGHT_FIELDS.map(f => (
              <li key={f.key}>
                <span>{f.label}</span>
                <b>{Math.round(weights[f.key] * 100)}%</b>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section className={s.list} aria-labelledby="progress-materials">
        <div className={s.listHead}>
          <h2 id="progress-materials" className={s.listTitle}>
            按资料分解
          </h2>
          {materials.length > 0 && <span className={s.listMeta}>{materials.length} 份</span>}
        </div>

        {engine.isLoading ? (
          <div className={s.stack}>
            <Skeleton height={180} radius={12} />
            <Skeleton height={180} radius={12} />
          </div>
        ) : engine.isError ? (
          <Notice
            tone="danger"
            title="进度没能加载"
            actions={
              <Button size="sm" onClick={() => void engine.refetch()}>
                重试
              </Button>
            }
          >
            {getApiErrorMessage(engine.error, '请检查后端是否启动')}
          </Notice>
        ) : materials.length === 0 ? (
          <Empty
            icon={<Library />}
            title={includeAll ? '还没有可计算进度的资料' : '还没有教材'}
            body={
              includeAll
                ? '上传资料并完成一些练习后，这里会按资料汇总进度。'
                : '资料库里被识别为教材的资料会出现在这里。打开“包含非教材”可以查看全部资料。'
            }
            actions={
              <Button size="sm" onClick={() => navigate('/materials')}>
                去资料库
              </Button>
            }
          />
        ) : (
          <div className={s.stack}>
            {materials.map(m => (
              <MaterialCard key={m.material_id} material={m} onChanged={() => void engine.refetch()} onReplan={() => setReplanFor(m)} />
            ))}
          </div>
        )}
      </section>

      <ReplanDialog material={replanFor} onClose={() => setReplanFor(null)} />
    </Page>
  )
}

function WeightEditor({ draft, onChange, onApply, dirty }: { draft: Weights; onChange: (w: Weights) => void; onApply: () => void; dirty: boolean }) {
  const total = Math.round((draft.chapter + draft.quiz + draft.wrong + draft.output) * 100)
  return (
    <div className={s.editor}>
      <p className={s.editorTitle}>进度权重</p>
      {WEIGHT_FIELDS.map(f => (
        <div key={f.key} className={s.editorRow}>
          <div className={s.editorLabel}>
            <span>{f.label}</span>
            <b>{Math.round(draft[f.key] * 100)}%</b>
          </div>
          <Slider
            min={0}
            max={1}
            step={0.05}
            value={draft[f.key]}
            ariaLabel={`${f.label}权重`}
            onValueChange={v => onChange({ ...draft, [f.key]: v })}
          />
        </div>
      ))}
      <p className={s.editorFoot} data-off={total !== 100 || undefined}>
        合计 {total}%{total !== 100 && '，可以先归一化'}
      </p>
      <div className={s.editorActions}>
        <Button size="sm" variant="ghost" onClick={() => onChange(normalizeWeights(draft))} disabled={total === 100 || total === 0}>
          归一化
        </Button>
        <PopoverClose asChild>
          <Button size="sm" variant="primary" onClick={onApply} disabled={!dirty}>
            应用并重算
          </Button>
        </PopoverClose>
      </div>
    </div>
  )
}

function MaterialCard({ material: m, onChanged, onReplan }: { material: ProgressMaterialItem; onChanged: () => void; onReplan: () => void }) {
  const navigate = useNavigate()
  const tasksWritten = useTasksWritten()
  const [busy, setBusy] = useState<'analyze' | 'classify' | 'plan' | 'tasks' | 'week' | null>(null)
  const [plan, setPlan] = useState<MaterialPlan | null>(null)
  const [planOpen, setPlanOpen] = useState(false)
  const chapters = chaptersOf(m.structure)

  const run = async (kind: NonNullable<typeof busy>, fn: () => Promise<void>) => {
    setBusy(kind)
    try {
      await fn()
    } finally {
      setBusy(null)
    }
  }

  const goalAction = (goalId: number) => [{ label: '查看目标', onClick: () => navigate(`/goals?goal=${goalId}`) }]

  const analyze = () =>
    run('analyze', async () => {
      try {
        const r = await analyzeMaterialForProgress(m.material_id)
        toast.success(`分析完成：${r.is_textbook ? '教材型' : '非教材型'}`, {
          description: `判定置信度 ${Math.round(r.confidence * 100)}%，识别出 ${r.chapter_count} 个章节。`,
        })
        onChanged()
      } catch (error) {
        toast.error(getApiErrorMessage(error, 'AI 分析失败'))
      }
    })

  const classify = (next: boolean) =>
    run('classify', async () => {
      try {
        await setMaterialClassification(m.material_id, next)
        toast.success(next ? '已标记为教材' : '已标记为非教材')
        onChanged()
      } catch (error) {
        toast.error(getApiErrorMessage(error, '更新分类失败'))
      }
    })

  const togglePlan = () => {
    if (planOpen) {
      setPlanOpen(false)
      return
    }
    if (plan) {
      setPlanOpen(true)
      return
    }
    void run('plan', async () => {
      try {
        setPlan(await getMaterialLearningPlan(m.material_id))
        setPlanOpen(true)
      } catch (error) {
        toast.error(getApiErrorMessage(error, '加载学习路径失败'))
      }
    })
  }

  const makeTasks = () =>
    run('tasks', async () => {
      try {
        const r = await generateTrainingTasks(m.material_id)
        tasksWritten()
        toast.success(`已生成 ${r.created_task_count} 个训练任务`, { actions: goalAction(r.goal_id) })
      } catch (error) {
        toast.error(getApiErrorMessage(error, '生成训练任务失败'))
      }
    })

  const makeWeek = () =>
    run('week', async () => {
      try {
        const r = await generate7DayPlan(m.material_id, 7)
        tasksWritten()
        toast.success(`已生成 ${r.created_task_count} 个计划任务`, { description: '排在接下来 7 天。', actions: goalAction(r.goal_id) })
      } catch (error) {
        toast.error(getApiErrorMessage(error, '生成 7 天计划失败'))
      }
    })

  return (
    <article className={s.card} aria-labelledby={`material-${m.material_id}`}>
      <header className={s.cardHead}>
        <div className={s.cardTitleWrap}>
          <h3 id={`material-${m.material_id}`} className={s.cardTitle} title={m.title}>
            {m.title}
          </h3>
          <div className={s.badges}>
            <Badge tone={m.is_textbook ? 'success' : 'neutral'}>{m.is_textbook ? '教材' : '非教材'}</Badge>
            {m.profile_source && <Badge variant="outline">{SOURCE_LABEL[m.profile_source] ?? m.profile_source}</Badge>}
            {m.textbook_confidence > 0 && <span className={s.meta}>判定置信度 {Math.round(m.textbook_confidence * 100)}%</span>}
            {m.chapter_count > 0 && <span className={s.meta}>{m.chapter_count} 章</span>}
          </div>
        </div>
        <div className={s.overall}>
          <span className={s.overallValue}>
            {pct(m.overall_progress)}
            <small>%</small>
          </span>
          <span className={s.overallLabel}>资料进度</span>
        </div>
      </header>

      <ul className={s.metrics}>
        {METRICS.map(({ key, label }) => {
          const v = pct(m[key] as number | undefined)
          return (
            <li key={key} className={s.metric}>
              <span className={s.metricLabel}>{label}</span>
              <b className={s.metricValue}>{v}%</b>
              <ProgressBar value={v / 100} label={label} className={s.metricBar} />
            </li>
          )
        })}
      </ul>

      {chapters.length > 0 && (
        <details className={s.structure}>
          <summary>
            <ChevronDown aria-hidden />
            教材结构（AI 提炼）· {chapters.length} 章
          </summary>
          <ol className={s.chapterList}>
            {chapters.slice(0, 6).map((c, i) => (
              <li key={`${c.title}-${i}`}>
                <span className={s.chapterTitle}>{c.title}</span>
                <span className={s.chapterMeta}>知识点：{c.keyPoints.slice(0, 4).join(' / ') || '—'}</span>
                <span className={s.chapterMeta}>题型：{c.questionTypes.slice(0, 4).join(' / ') || '—'}</span>
              </li>
            ))}
          </ol>
          {chapters.length > 6 && <p className={s.more}>另有 {chapters.length - 6} 章未展示</p>}
        </details>
      )}

      {planOpen && plan && <PlanPanel plan={plan} />}

      <footer className={s.cardFoot}>
        <label className={s.toggle}>
          <Switch checked={m.is_textbook} onCheckedChange={v => void classify(v)} disabled={busy === 'classify'} ariaLabel="按教材计算" />
          按教材计算
        </label>
        <div className={s.cardActions}>
          <Button size="sm" variant="ghost" icon={<Sparkles />} loading={busy === 'analyze'} onClick={() => void analyze()}>
            AI 分析
          </Button>
          <Button size="sm" variant={planOpen ? 'soft' : 'ghost'} icon={<Route />} loading={busy === 'plan'} aria-expanded={planOpen} onClick={togglePlan}>
            学习路径
          </Button>
          <Menu
            minWidth={200}
            trigger={
              <Button size="sm" variant="secondary" iconRight={<ChevronDown />} loading={busy === 'tasks' || busy === 'week'}>
                安排任务
              </Button>
            }
            items={[
              { key: 'tasks', label: '生成训练任务', icon: <ListChecks />, hint: '按题型', onSelect: () => void makeTasks() },
              { key: 'week', label: '生成 7 天计划', icon: <CalendarRange />, onSelect: () => void makeWeek() },
              { key: 'sep', type: 'separator' },
              { key: 'replan', label: '动态重排…', icon: <Shuffle />, onSelect: onReplan },
            ]}
          />
        </div>
      </footer>
    </article>
  )
}

function PlanPanel({ plan }: { plan: MaterialPlan }) {
  const path = plan.chapter_path.slice(0, 8)
  const pack = plan.training_pack.slice(0, 8)
  return (
    <div className={s.plan}>
      <section className={s.planCol} aria-label="章节学习路径">
        <p className={s.planTitle}>章节学习路径 · 按优先级</p>
        {path.length === 0 ? (
          <p className={s.muted}>还没有章节数据，先做一次 AI 分析。</p>
        ) : (
          <ol className={s.path}>
            {path.map(c => {
              const meta = PRIORITY_META[c.priority]
              return (
                <li key={c.chapter_id}>
                  <div className={s.pathHead}>
                    <span className={s.pathTitle}>{c.chapter_title}</span>
                    <Badge tone={meta?.tone ?? 'neutral'}>{meta?.label ?? c.priority}</Badge>
                  </div>
                  <span className={s.chapterMeta}>
                    掌握 {pct(c.mastery_level)}% · 题 {c.question_count} · 错题 {c.wrong_count}
                    {c.question_types.length > 0 && ` · ${c.question_types.join(' / ')}`}
                  </span>
                </li>
              )
            })}
          </ol>
        )}
      </section>
      <section className={s.planCol} aria-label="题型训练包">
        <p className={s.planTitle}>题型训练包</p>
        {pack.length === 0 ? (
          <p className={s.muted}>还没有题目记录。</p>
        ) : (
          <ul className={s.pack}>
            {pack.map(t => (
              <li key={t.question_type}>
                <span>{t.question_type}</span>
                <span className={s.chapterMeta}>
                  错 {t.wrong}/{t.total} · 建议 <b>{t.suggest_count}</b> 题
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}

function ReplanDialog({ material, onClose }: { material: ProgressMaterialItem | null; onClose: () => void }) {
  const navigate = useNavigate()
  const tasksWritten = useTasksWritten()
  const [mode, setMode] = useState<ReplanMode>('balanced')
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<ReplanResult | null>(null)

  const close = () => {
    if (running) return
    onClose()
    setResult(null)
  }

  const apply = async () => {
    if (!material) return
    setRunning(true)
    try {
      const r = await adaptiveReplan(material.material_id, { days: 7, focus_mode: mode })
      setResult({ ...r, preview: r.preview ?? [] })
      tasksWritten()
    } catch (error) {
      toast.error(getApiErrorMessage(error, '动态重排失败'))
    } finally {
      setRunning(false)
    }
  }

  return (
    <Dialog
      open={material !== null}
      onOpenChange={v => !v && close()}
      width={30}
      title={result ? `已重排 ${result.rescheduled} 个任务` : '动态重排未来 7 天'}
      description={
        !material
          ? undefined
          : result
            ? `已按「${REPLAN_MODES.find(m => m.value === mode)?.title}」把「${material.title}」的任务排进接下来 ${result.days} 天。`
            : `「${material.title}」关联目标下未完成的任务会按新顺序排进日程。`
      }
      footer={
        result ? (
          <>
            <Button variant="ghost" onClick={() => navigate(`/goals?goal=${result.goal_id}`)}>
              查看目标
            </Button>
            <Button variant="primary" onClick={close}>
              完成
            </Button>
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={close} disabled={running}>
              取消
            </Button>
            <Button variant="primary" loading={running} onClick={() => void apply()}>
              重排
            </Button>
          </>
        )
      }
    >
      {result ? (
        result.preview.length === 0 ? (
          <p className={s.muted}>没有需要调整的任务。</p>
        ) : (
          <ul className={s.preview}>
            {result.preview.map(t => (
              <li key={t.task_id}>
                <span className={s.previewTitle}>{t.title}</span>
                <span className={s.chapterMeta}>
                  {t.planned_date || '未定日期'} · 优先级 {t.priority}
                </span>
              </li>
            ))}
          </ul>
        )
      ) : (
        <RadioCards value={mode} onValueChange={setMode} ariaLabel="重排偏好" options={REPLAN_MODES} />
      )}
    </Dialog>
  )
}
