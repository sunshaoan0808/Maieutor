import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Check, Sparkles, Upload } from 'lucide-react'
import { ConnectAIPanel } from './ConnectAIPanel'
import { startSamplePractice } from '../../services/outcomeApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { tr } from '../../i18n'
import { getAllProviders } from '../../services/aiSettingsApi'
import { Button, Dialog, Field, Input, toast } from '../../ui'
import { getOnboardingStatus, seedDemoWorkspace } from '../../services/systemApi'
import { completeProactivityOnboarding } from '../../services/coachApi'
import { qk } from '../../app/queryClient'
import { useShell } from '../../app/shell/shellStore'
import s from './onboarding.module.css'

const LOOP = [
  { key: '资料', title: '放进资料' },
  { key: '计划', title: '定下今天一件事' },
  { key: '专注', title: '专注学习' },
  { key: '复盘', title: '复盘巩固' },
] as const

export function OnboardingDialog() {
  const open = useShell(st => st.onboardingOpen)
  const setOpen = useShell(st => st.setOnboardingOpen)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const status = useQuery({ queryKey: qk.onboarding, queryFn: getOnboardingStatus, staleTime: 30_000 })
  const [seeding, setSeeding] = useState(false)
  const [openingPractice, setOpeningPractice] = useState(false)
  const [connectingAI, setConnectingAI] = useState(false)
  const [learningGoal, setLearningGoal] = useState('')
  const providers = useQuery({ queryKey: qk.providers, queryFn: getAllProviders, staleTime: 30_000 })
  const hasAI = (providers.data ?? []).some(p => p.enabled && !!p.model && !!p.api_key_masked && !p.requires_key_confirmation)
  const done = new Set(status.data?.completed_steps ?? [])
  const counts = status.data?.counts ?? {}

  const finish = (path?: string) => {
    if (!useShell.getState().onboardingOpen) return
    setConnectingAI(false)
    setOpen(false)
    if (path) navigate(path)
    // The guide is already dismissed. A preference refresh must not gate a lesson.
    void completeProactivityOnboarding()
      .then(() => qc.invalidateQueries({ queryKey: qk.coachPreferences }))
      .catch(() => { /* Keep the user's existing reminder preferences. */ })
  }
  const close = () => void finish()
  const go = (path: string) => void finish(path)

  const practice = async () => {
    setOpeningPractice(true)
    try {
      const result = await startSamplePractice()
      finish('/practice/' + result.task_id)
    } catch (cause) {
      toast.error(getApiErrorMessage(cause, '练习暂时无法打开，请重试。'))
    } finally {
      setOpeningPractice(false)
    }
  }

  const seed = async () => {
    setSeeding(true)
    try {
      const res = await seedDemoWorkspace()
      toast.success(res.already_seeded ? '示例数据已经在你的工作台里了' : '示例学习闭环已准备好', {
        description: '从「今天」开始，按复习、任务、专注、复盘的顺序走一遍。',
      })
      // Old drafts belong to the pre-seed brief. Only the new brief may request its drafts.
      void qc.invalidateQueries({ predicate: query => query.queryKey[1] !== 'action-draft' })
      go('/today')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '导入示例数据失败，请稍后重试')
    } finally {
      setSeeding(false)
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={value => (value ? setOpen(true) : close())}
      width={38}
      title={<span className="mx-serif">先跑通一个学习闭环</span>}
      description="启问把资料、计划、专注和复盘连成闭环，每条建议都能追溯到你的学习记录。"
    >
      {connectingAI ? (
        <ConnectAIPanel
          onSkip={() => setConnectingAI(false)}
          onConnected={() => go('/coach?draft=' + encodeURIComponent(learningGoal.trim()))}
        />
      ) : (
        <div className={s.body}>
          <ol className={s.loop} role="list" aria-label={tr('学习闭环步骤')}>
            {LOOP.map((step, i) => {
              const completed = isDone(step.key, done, counts)
              return (
                <li key={step.key} className={s.step} data-done={completed || undefined}>
                  <span className={s.stepIdx} aria-hidden>
                    {completed ? <Check /> : i + 1}
                  </span>
                  <span className={s.stepTitle}>{tr(step.title)}</span>
                </li>
              )
            })}
          </ol>

          <div className={s.choices}>
            <section className={s.choice} data-primary={hasAI || undefined}>
              <div className={s.choiceHead}>
                <span className={s.choiceBadge}>{tr('方式 1')}</span>
                <strong className={s.choiceTitle}>{tr('写下你的学习目标')}</strong>
              </div>
              <Field
                label="这次想学会什么？"
                htmlFor="onboarding-goal"
                hint="写下自己的目标，教练会先了解你的基础，再与你讨论学习方案。"
              >
                <Input
                  id="onboarding-goal"
                  value={learningGoal}
                  maxLength={500}
                  onChange={event => setLearningGoal(event.target.value)}
                  placeholder="例如：能独立解释数据库索引，并回答面试中的应用题"
                />
              </Field>
              <div className={s.choiceActions}>
                <Button
                  variant={hasAI || learningGoal.trim() ? 'primary' : 'secondary'}
                  disabled={!learningGoal.trim() || openingPractice || seeding}
                  onClick={() => {
                    if (hasAI) go('/coach?draft=' + encodeURIComponent(learningGoal.trim()))
                    else setConnectingAI(true)
                  }}
                >
                  从这个目标开始
                </Button>
                <Button
                  variant="secondary"
                  icon={<Upload />}
                  disabled={openingPractice || seeding}
                  onClick={() => finish('/materials?upload=1')}
                >
                  {tr('用我的教材')}
                </Button>
              </div>
            </section>

            <section className={s.choice} data-primary={!hasAI || undefined}>
              <div className={s.choiceHead}>
                <span className={s.choiceBadge}>{tr('方式 2')}</span>
                <strong className={s.choiceTitle}>{tr('1 分钟体验示例或样题')}</strong>
              </div>
              <p className={s.choiceDesc}>
                {tr('无需配置模型 Key，先用示例数据走通闭环，或直接试做一道检索样题。')}
              </p>
              <div className={s.choiceActions}>
                <Button
                  variant={!hasAI && !learningGoal.trim() ? 'primary' : 'ghost'}
                  iconRight={<ArrowRight />}
                  loading={openingPractice}
                  disabled={seeding}
                  onClick={() => void practice()}
                >
                  {tr('试做一道样题')}
                </Button>
                <Button
                  variant="secondary"
                  icon={<Sparkles />}
                  loading={seeding}
                  disabled={openingPractice}
                  onClick={() => void seed()}
                >
                  {seeding ? '正在准备示例…' : '用示例数据体验'}
                </Button>
              </div>
            </section>
          </div>

          <div className={s.foot}>
            <span className={s.footHint}>{tr('教练风格与提醒频率可随时在设置中调整。')}</span>
            <Button variant="ghost" size="sm" onClick={close}>
              稍后再说
            </Button>
          </div>
        </div>
      )}
    </Dialog>
  )
}

function isDone(key: string, done: Set<string>, counts: Record<string, number>): boolean {
  if (key === '资料') return done.has('已有学习资料') || (counts.materials ?? 0) > 0
  if (key === '计划') return done.has('已有目标或任务') || (counts.goals ?? 0) > 0
  if (key === '专注') return done.has('完成过专注记录') || (counts.pomodoros ?? 0) > 0
  if (key === '复盘') return done.has('已有笔记或复盘') || (counts.notes ?? 0) > 0
  return false
}
