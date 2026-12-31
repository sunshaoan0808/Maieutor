import { useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, CalendarClock, ChevronDown, GraduationCap, MessageSquareText, ArrowRight } from 'lucide-react'
import { Button, Dialog, Notice, Skeleton, toast } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  confirmStudyPlan, previewStudyPlan,
  type StudyPlanAdjustments, type StudyPlanOption,
  type StudyPlanPreviewResponse, type StudyPlanResult,
} from '../../services/planProposalApi'
import { useLocaleStore } from '../../i18n'
import { localDay } from '../../lib/dates'
import { qk } from '../../app/queryClient'
import { syncEngine } from '../../sync/SyncEngine'
import { usePlanProposal } from './usePlanProposal'
import s from './planProposal.module.css'

const DAYS_ZH = ['一', '二', '三', '四', '五', '六', '日']
const DAYS_EN = ['M', 'T', 'W', 'T', 'F', 'S', 'S']

interface Props {
  proposalId: number | null
  analysis?: { status: string; ai: string; chapterCount: number; withoutPoints: number } | null
  onClose: () => void
  onConfirmed?: (result: StudyPlanResult) => void
  onStartLesson?: (route: string) => void
  onDiscuss?: () => void
  routeSchedule?: boolean
}
type PreviewState = { signature: string; data: StudyPlanPreviewResponse }

const minStart = (value: string) => value < localDay() ? localDay() : value

export function PlanProposalSheet(props: Props) {
  const { proposalId, analysis, onClose, onConfirmed, onStartLesson, onDiscuss } = props
  const query = usePlanProposal(proposalId)
  const qc = useQueryClient()
  const locale = useLocaleStore(state => state.locale)
  const en = locale === 'en-US'
  const t = (zh: string, english: string) => en ? english : zh
  const readDay = (value: string) => {
    try {
      return new Date(value + 'T12:00:00').toLocaleDateString(locale, {
        month: 'short', day: 'numeric', weekday: 'short', year: 'numeric',
      })
    } catch { return value }
  }
  const [initialId, setInitialId] = useState<number | null>(null)
  const [optionKey, setOptionKey] = useState('')
  const [weekdays, setWeekdays] = useState<number[]>([])
  const [perSession, setPerSession] = useState(1)
  const [startDate, setStartDate] = useState(localDay())
  const [deadline, setDeadline] = useState('')
  const [autoDeadline, setAutoDeadline] = useState(false)
  const [goalTitle, setGoalTitle] = useState('')
  const [chapterIds, setChapterIds] = useState<number[]>([])
  const [expanded, setExpanded] = useState(false)
  const [allTasks, setAllTasks] = useState(false)
  const [preview, setPreview] = useState<PreviewState | null>(null)
  const [previewPending, setPreviewPending] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [result, setResult] = useState<StudyPlanResult | null>(null)
  const [error, setError] = useState('')
  const revisionRef = useRef(1)
  const lastRequest = useRef<Promise<void>>(Promise.resolve())
  const generation = useRef(0)
  const confirmationKey = useRef<string | null>(null)

  const doc = query.data
  const options = doc?.payload.options ?? []
  const chapters = doc?.payload.chapters ?? []
  const activeOption = options.find(option => option.key === optionKey) ?? options[0]
  const fixedTasks = activeOption?.kind === 'custom_tasks' || activeOption?.kind === 'reschedule'
  const reschedule = activeOption?.kind === 'reschedule'

  useEffect(() => {
    if (!doc || initialId === doc.id) return
    const chosen = options.find(o => o.key === doc.decision?.option_key)
      ?? options.find(o => o.recommended)
      ?? options[0]
    if (!chosen) return
    const params = doc.decision?.params ?? chosen.params
    setInitialId(doc.id)
    setOptionKey(doc.decision?.option_key ?? chosen.key)
    setWeekdays(params?.weekdays ?? [])
    setPerSession(params?.per_session ?? 1)
    setStartDate(minStart(params?.start_date ?? localDay()))
    setDeadline(params?.deadline ?? '')
    setChapterIds(params?.chapter_ids ?? [])
    setGoalTitle(doc.decision?.goal_title ?? doc.payload.goal_title)
    setAutoDeadline(doc.decision?.option_key === 'deadline')
    setResult(doc.result)
    revisionRef.current = doc.revision
  }, [doc, initialId, options])

  const optionsWithDeadline = useMemo(() => {
    if (fixedTasks || doc?.source === 'coach' || !deadline
        || options.some(option => option.key === 'deadline')) return options
    const fallback = options[0]
    if (!fallback) return options
    return [...options, {
      ...fallback, key: 'deadline',
      label: t('按截止日期', 'By deadline'),
      summary: t('尝试在指定日期前完成。', 'Try to finish by your deadline.'),
      recommended: false,
    } satisfies StudyPlanOption]
  }, [options, deadline, en, fixedTasks, doc?.source])

  const adjustments: StudyPlanAdjustments = fixedTasks
    ? (reschedule ? {} : { goal_title: goalTitle })
    : {
        ...(!autoDeadline ? { weekdays, per_session: perSession } : {}),
        start_date: startDate,
        deadline: deadline || null,
        chapter_ids: chapterIds,
        goal_title: goalTitle,
      }
  const signature = JSON.stringify([proposalId, optionKey, adjustments])
  const isCurrent = preview?.signature === signature
  const status = doc?.status ?? 'pending'
  const savedResult = result ?? doc?.result ?? null

  // Preview is serialized across keystrokes; only the newest preview can be
  // confirmed. An older response may update revision but never overwrite the
  // currently selected task list.
  useEffect(() => {
    if (!proposalId || !doc || initialId !== proposalId
        || status !== 'pending' || !optionKey || (!fixedTasks && chapterIds.length === 0)) return
    const requestGeneration = ++generation.current
    setPreviewPending(true)
    const timer = window.setTimeout(() => {
      const data = { ...adjustments }
      lastRequest.current = lastRequest.current.then(async () => {
        if (requestGeneration !== generation.current) return
        try {
          const response = await previewStudyPlan(
            proposalId, optionKey, revisionRef.current, data,
          )
          revisionRef.current = response.revision
          if (requestGeneration === generation.current) {
            setPreview({ signature, data: response })
            setPreviewPending(false)
            setError('')
            confirmationKey.current = null
          }
        } catch (reason) {
          if (requestGeneration === generation.current) {
            setPreviewPending(false)
            setError(getApiErrorMessage(reason, '预览没能更新，请再试一次'))
          }
        }
      })
    }, 320)
    return () => { window.clearTimeout(timer) }
  // signature is the stable serialized value for all controls.
  }, [proposalId, initialId, doc?.id, status, signature])

  const selectOption = (option: StudyPlanOption) => {
    setOptionKey(option.key)
    if (option.key === 'deadline') {
      setAutoDeadline(true)
    } else if (option.params) {
      setAutoDeadline(false)
      setWeekdays(option.params.weekdays)
      setPerSession(option.params.per_session)
      setStartDate(minStart(option.params.start_date))
      setDeadline(option.params.deadline ?? '')
      setChapterIds(option.params.chapter_ids)
    } else {
      setAutoDeadline(false)
      setDeadline('')
      setChapterIds([])
    }
  }

  const confirm = async () => {
    if (!proposalId || !preview || !isCurrent || previewPending || status !== 'pending') return
    setConfirming(true)
    try {
      if (!confirmationKey.current) confirmationKey.current = crypto.randomUUID()
      const accepted = await confirmStudyPlan(
        proposalId, preview.data.revision, preview.data.preview_hash,
        confirmationKey.current,
      )
      setResult(accepted)
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: qk.dashboard })
      void qc.invalidateQueries({ queryKey: ['materials'] })
      void qc.invalidateQueries({ queryKey: ['review'] })
      void qc.invalidateQueries({ queryKey: ['plan-proposals', proposalId] })
      void syncEngine.syncAll()
      onConfirmed?.(accepted)
      toast.success(reschedule
        ? t('任务重排已确认', 'Task rescheduling confirmed')
        : t('学习方案已经建立', 'Your study plan is ready'))
    } catch (reason) {
      setError(getApiErrorMessage(reason, '建立失败，请检查方案状态'))
      if ((reason as { status?: number }).status === 409) {
        void qc.invalidateQueries({ queryKey: ['plan-proposals', proposalId] })
      }
    } finally {
      setConfirming(false)
    }
  }

  const chooseWeekday = (value: number) => {
    setAutoDeadline(false)
    setWeekdays(current => current.includes(value)
      ? (current.length === 1 ? current : current.filter(day => day !== value))
      : [...current, value].sort())
  }
  const selected = optionsWithDeadline.find(option => option.key === optionKey)
  const showing = isCurrent ? preview!.data : doc?.decision?.preview
  const currentTasks = showing?.tasks ?? selected?.preview.tasks ?? []
  const sessions = showing?.sessions ?? selected?.preview.sessions ?? 0
  const firstTasks = allTasks ? currentTasks : currentTasks.slice(0, 3)
  const isPending = status === 'pending' && !savedResult

  return (
    <Dialog
      open={proposalId !== null}
      onOpenChange={open => { if (!open) onClose() }}
      title={savedResult
        ? (reschedule ? t('任务重排已确认', 'Rescheduling confirmed')
            : t('学习方案已建立', 'Study plan created'))
        : (reschedule ? t('确认任务日期调整', 'Review task date changes')
            : props.routeSchedule ? t('按路线排期', 'Schedule this route')
            : t('选一个学习方案', 'Choose a study plan'))}
      description={reschedule
        ? t('逐条检查旧日期和新日期，确认后才会更改任务。',
            'Compare original and proposed dates. Nothing changes until you confirm.')
        : t('先看全部任务和日期，确认后才会建立。', 'Review every task and date before creating anything.')}
      width={47.5}
      className={s.sheet}
      footer={
        savedResult ? (
          <>
            <Button variant="ghost" onClick={onClose}>{t('关闭', 'Close')}</Button>
            {!reschedule && savedResult.first_task?.chapter_id ? (
              <Button
                variant="primary"
                iconRight={<ArrowRight size={14} />}
                onClick={() => {
                  onClose()
                  onStartLesson?.(`/lesson/${savedResult.goal_id}/${savedResult.first_task!.chapter_id}`)
                }}
              >
                {t('开始第一课', 'Start first lesson')}
              </Button>
            ) : (
              <Button variant="primary" onClick={onClose}>{t('完成', 'Done')}</Button>
            )}
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>{t('先不建', 'Not now')}</Button>
            <Button variant="primary" loading={confirming}
              disabled={!isPending || previewPending || !isCurrent || (!fixedTasks && chapterIds.length === 0)}
              onClick={() => void confirm()}>
              {reschedule
                ? t('确认重排 ' + currentTasks.length + ' 项', 'Confirm ' + currentTasks.length + ' date changes')
                : doc?.goal_id
                  ? t('加入 ' + currentTasks.length + ' 个任务', 'Add ' + currentTasks.length + ' tasks')
                  : t('建立目标和 ' + currentTasks.length + ' 个任务',
                      'Create goal and ' + currentTasks.length + ' tasks')}
            </Button>
          </>
        )
      }
    >
      {query.isLoading || (doc && initialId !== doc.id) ? (
        <div className={s.loading}><Skeleton height={60} /><Skeleton height={140} /><Skeleton height={100} /></div>
      ) : query.isError || !doc ? (
        <Notice tone="danger" title={t('方案读取失败', 'Could not load plan')}>
          {getApiErrorMessage(query.error, '刷新后再试')}
          <Button size="sm" onClick={() => void query.refetch()}>{t('重试', 'Retry')}</Button>
        </Notice>
      ) : savedResult ? (
        <section className={s.created} aria-live="polite">
          <CheckCircle2 size={44} aria-hidden />
          {reschedule ? (
            <>
              <h3>{t('已重排 ' + (savedResult.rescheduled ?? 0) + ' 个任务',
                'Rescheduled ' + (savedResult.rescheduled ?? 0) + ' tasks')}</h3>
              {(savedResult.skipped?.length ?? 0) > 0 && (
                <Notice tone="warning" title={t('部分任务已有新变化', 'Some tasks changed elsewhere')}>
                  {t('跳过 ' + savedResult.skipped!.length + ' 个任务，保留其他设备上的修改。',
                    'Skipped ' + savedResult.skipped!.length + ' tasks, preserving edits from other devices.')}
                  <ul>{savedResult.skipped!.map(item => <li key={item.task_id}>{item.title}</li>)}</ul>
                </Notice>
              )}
            </>
          ) : (
            <>
              <h3>{t('已建立目标「' + savedResult.goal.title + '」和 ' + savedResult.tasks.length + ' 个学习任务',
                     'Created ' + savedResult.goal.title + ' with ' + savedResult.tasks.length + ' study tasks')}</h3>
              <p>{t('第一件：', 'First: ')}{savedResult.first_task?.title ?? t('查看目标页', 'See your goals')}</p>
              <p>{savedResult.first_task?.planned_date}</p>
            </>
          )}
        </section>
      ) : status !== 'pending' ? (
        <Notice tone="warning" title={t('这个方案不能再确认', 'This proposal is no longer available')}>
          {status === 'expired' ? t('方案已过期，请重新分析资料。', 'The plan has expired. Please analyze the material again.')
          : status === 'superseded' ? t('这个方案已被新方案替换。', 'A newer plan replaced this one.')
          : t('这个方案已放弃。', 'The plan was dismissed.')}
        </Notice>
      ) : (
        <div className={s.body}>
          <p className={s.subtitle}>
            <GraduationCap size={15} aria-hidden /> {doc.payload.material_title}
            {!fixedTasks && <> {' · '}{chapters.length} {t('章', 'chapters')}</>}
            {doc.goal_id && !reschedule && ' · ' + t('加入「' + doc.payload.existing_goal_title + '」',
               'Adding to ' + doc.payload.existing_goal_title)}
          </p>
          {!fixedTasks && <p className={s.info}>{t('每章学完后会自动安排复习。', 'Reviews are scheduled automatically after each chapter.')}</p>}
          {analysis?.status === 'partial' && (
            <Notice tone="ink" title={analysis.ai === 'not_configured'
              ? t('章节已识别，尚未连接 AI', 'Chapter headings found; no AI connected')
              : t('部分章节要点尚未生成', 'Some key points are unavailable')}>
              {analysis.ai === 'not_configured'
                ? t('已经按原文识别章节。连接 AI 后可重新分析补充要点。',
                    'Chapters were identified from the source. Connect an AI later to add key points.')
                : t('还有 ' + analysis.withoutPoints + ' 章待补要点，不影响先定学习计划。',
                    analysis.withoutPoints + ' chapters have no key points yet. You can still plan your study.')}
            </Notice>
          )}
          {!fixedTasks && <label className={s.deadline}>
            <span><CalendarClock size={15} aria-hidden /> {t('我有截止日期', 'I have a deadline')}</span>
            <input type="date" min={localDay()} value={deadline}
              onChange={event => setDeadline(event.target.value)} />
          </label>}

          <div className={s.options} role="radiogroup" aria-label={t('学习方案', 'Study plan')}>
            {optionsWithDeadline.map(option => (
              <button key={option.key} type="button" role="radio"
                aria-checked={option.key === optionKey}
                className={s.option}
                onClick={() => selectOption(option)}
                onKeyDown={event => {
                  if (!['ArrowRight','ArrowLeft','ArrowDown','ArrowUp'].includes(event.key)) return
                  event.preventDefault()
                  const jump = event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1
                  const index = optionsWithDeadline.findIndex(o => o.key === optionKey)
                  const next = optionsWithDeadline[(index + jump + optionsWithDeadline.length) % optionsWithDeadline.length]
                  selectOption(next)
                  const group = event.currentTarget.parentElement
                  group?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[optionsWithDeadline.indexOf(next)]?.focus()
                }}>
                <span className={s.optionTitle}>
                  {option.label}
                  {option.recommended && <small>{t('推荐', 'Recommended')}</small>}
                </span>
                <strong>
                  {reschedule
                    ? (option.key === optionKey && isCurrent ? currentTasks.length : option.preview.tasks.length)
                    : t('约 ', 'About ') + (
                      option.key === optionKey && isCurrent ? sessions : option.preview.sessions
                    )}
                  {reschedule ? t(' 项调整', ' date changes') : t(' 次学习', ' sessions')}</strong>
                <span>{option.summary}</span>
                {(option.key === optionKey && isCurrent
                  ? preview!.data.finish_date : option.preview.finish_date) && (
                  <span>{t('完成于 ', 'Finish by ')}
                    {readDay((option.key === optionKey && isCurrent
                      ? preview!.data.finish_date : option.preview.finish_date)!)}
                  </span>
                )}
              </button>
            ))}
          </div>
          <div className={s.preview} aria-live="polite">
            <div className={s.sectionHead}>
              <h3>{reschedule ? t('日期变更预览', 'Date changes') : t('学习任务预览', 'Task preview')}</h3>
              <span>{currentTasks.length} {t('个任务', 'tasks')}</span>
            </div>
            {showing?.deadline && (
              <p className={showing.deadline.on_time ? s.onTime : s.late}>
                {showing.deadline.on_time
                  ? t('✓ 截止日期前能学完', '✓ Finishes by the deadline')
                  : t('⚠ 比截止日晚 ' + showing.deadline.late_days + ' 天',
                      '⚠ ' + showing.deadline.late_days + ' days past the deadline')}
              </p>
            )}
            {previewPending && <p className={s.info}>{t('正在计算最新预览…', 'Updating preview…')}</p>}
            <ol className={s.taskList}>
              {firstTasks.map((task, index) => (
                <li key={(task.task_id ?? task.chapter_id ?? 'task') + '-' + index}>
                  <time>{reschedule
                    ? (task.from_date ? readDay(task.from_date) : t('未定', 'Unscheduled')) + ' → ' + readDay(task.planned_date)
                    : readDay(task.planned_date)}</time>
                  <span>{task.title}</span>
                  {task.minutes != null && <small>{task.minutes} min</small>}
                </li>
              ))}
            </ol>
            {currentTasks.length > 3 && (
              <Button variant="ghost" size="sm" onClick={() => setAllTasks(v => !v)}>
                {allTasks
                  ? t('收起全部任务', 'Collapse task list')
                  : t('查看全部 ' + currentTasks.length + ' 个任务',
                      'See all ' + currentTasks.length + ' tasks')}
              </Button>
            )}
          </div>

          {!reschedule && <button type="button" className={s.expand}
            aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>
            {t('调整', 'Adjust')} <ChevronDown size={16} aria-hidden />
          </button>}
          {expanded && !reschedule && (
            <div className={s.adjust}>
              <label>{t('目标名称', 'Goal title')}
                <input value={goalTitle} maxLength={120}
                  onChange={event => setGoalTitle(event.target.value)} />
              </label>
              {!fixedTasks && <>
              <fieldset>
                <legend>{t('学习日', 'Study days')}</legend>
                <div className={s.days}>
                  {(en ? DAYS_EN : DAYS_ZH).map((day, index) => (
                    <button type="button" key={index}
                      aria-pressed={weekdays.includes(index)}
                      onClick={() => chooseWeekday(index)}>{day}</button>
                  ))}
                </div>
              </fieldset>
              <fieldset>
                <legend>{t('每次学几章', 'Chapters per session')}</legend>
                <div className={s.days}>
                  {[1,2,3].map(count => (
                    <button type="button" key={count}
                      aria-pressed={perSession === count}
                      onClick={() => { setAutoDeadline(false); setPerSession(count) }}>
                      {count} {t('章', 'chapters')}
                    </button>
                  ))}
                </div>
              </fieldset>
              <label>{t('开始日期', 'Start date')}
                <input type="date" min={localDay()} value={startDate}
                  onChange={event => setStartDate(event.target.value)} />
              </label>
              <fieldset>
                <legend>{t('学习章节', 'Chapters to study')}</legend>
                <div className={s.selectAll}>
                  <Button variant="ghost" size="sm"
                    onClick={() => setChapterIds(chapters.map(c => c.id))}>
                    {t('全选', 'Select all')}
                  </Button>
                  <span>{t('掌握情况待验证时，不自动跳过章节。',
                    'Unverified mastery is not used to skip chapters.')}</span>
                </div>
                <div className={s.chapters}>
                  {chapters.map(chapter => (
                    <label key={chapter.id}>
                      <input type="checkbox" checked={chapterIds.includes(chapter.id)}
                        onChange={event => setChapterIds(ids => event.target.checked
                          ? chapters.map(c => c.id).filter(id => ids.includes(id) || id === chapter.id)
                          : ids.filter(id => id !== chapter.id))} />
                      <span>{chapter.title}</span>
                      {chapter.estimate == null && <small>{t('待验证', 'Unverified')}</small>}
                    </label>
                  ))}
                </div>
              </fieldset>
              </>}
            </div>
          )}

          {error && <Notice tone="danger" title={t('方案更新失败', 'Could not update plan')}>
            {error}
            <Button size="sm" onClick={() => void query.refetch()}>{t('刷新方案', 'Refresh plan')}</Button>
          </Notice>}
          {onDiscuss && <Button variant="ghost" icon={<MessageSquareText />}
            onClick={onDiscuss}>{t('和教练商量', 'Discuss with the coach')}</Button>}
          <p className={s.info}>{reschedule
            ? t('确认后只更新仍未被其他设备修改的任务日期。',
                'Only unchanged tasks will be rescheduled. Concurrent edits are preserved.')
            : t('确认后才会建立。之后可以在目标页修改或删除。',
                'Nothing is created until you confirm. You can change or delete it later on the Goals page.')}</p>
        </div>
      )}
    </Dialog>
  )
}
