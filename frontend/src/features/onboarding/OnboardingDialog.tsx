import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ConnectAIPanel } from './ConnectAIPanel'
import { startSamplePractice } from '../../services/outcomeApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { tr } from '../../i18n'
import { getAllProviders } from '../../services/aiSettingsApi'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, BookOpen, Check, Compass, Library, Sparkles } from 'lucide-react'
import { Button, Dialog, Field, Input, toast } from '../../ui'
import { getOnboardingStatus, seedDemoWorkspace } from '../../services/systemApi'
import { completeProactivityOnboarding, getCoachPreferences, updateCoachPreferences } from '../../services/coachApi'
import { qk } from '../../app/queryClient'
import { useShell } from '../../app/shell/shellStore'
import s from './onboarding.module.css'

const LOOP = [
  { key: '资料', title: '放进一份资料', body: '上传 PDF / Word / Markdown，或从笔记开始。' },
  { key: '计划', title: '定下今天的一件事', body: '教练把目标拆成当天能完成的最小行动。' },
  { key: '专注', title: '专注一段时间', body: '番茄钟记录你的节奏，也记录走神的原因。' },
  { key: '复盘', title: '用自己的话讲一遍', body: '讲不顺的地方会变成明天的复习与卡片。' },
]

export function OnboardingDialog() {
  const open = useShell(st => st.onboardingOpen)
  const setOpen = useShell(st => st.setOnboardingOpen)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const status = useQuery({ queryKey: qk.onboarding, queryFn: getOnboardingStatus, staleTime: 30_000 })
  const coach = useQuery({queryKey:qk.coachPreferences, queryFn:getCoachPreferences})
  const [quiet, setQuiet] = useState(false)
  const isQuiet = quiet || (coach.data?.proactivity_onboarded && coach.data.proactivity_level === 'quiet')
  const isActive = coach.data?.proactivity_onboarded && coach.data.proactivity_level === 'active'
  const [finishing, setFinishing] = useState(false)
  const [seeding, setSeeding] = useState(false)
  const [openingPractice, setOpeningPractice] = useState(false)
  const [connectingAI, setConnectingAI] = useState(false)
  const [learningGoal, setLearningGoal] = useState('')
  const providers = useQuery({ queryKey: qk.providers, queryFn: getAllProviders, staleTime: 30_000 })
  const hasAI = (providers.data ?? []).some(p => p.enabled && !!p.model && !!p.api_key_masked && !p.requires_key_confirmation)
  const done = new Set(status.data?.completed_steps ?? [])
  const counts = status.data?.counts ?? {}

  const finish = async (path?: string) => {
    if (finishing) return
    setFinishing(true)
    try {
      await completeProactivityOnboarding()
      await qc.invalidateQueries({queryKey:qk.coachPreferences})
      setConnectingAI(false); setOpen(false)
      if (path) navigate(path)
    } catch { toast.error('教练设置保存失败，请重试。') }
    finally { setFinishing(false) }
  }
  const close = () => void finish()
  const go = (path: string) => void finish(path)
  const chooseQuiet = async () => {
    setFinishing(true)
    try {
      const result = await updateCoachPreferences({proactivity_level:'quiet'})
      if (!result) throw new Error('save')
      setQuiet(true)
      await qc.invalidateQueries({queryKey:qk.coachPreferences})
      toast.success('已改为安静，只保留晚上的复习提醒。')
    } catch { toast.error('教练设置保存失败，请重试。') }
    finally { setFinishing(false) }
  }

  const practice = async () => {
    setOpeningPractice(true)
    try {
      const result = await startSamplePractice()
      await finish('/practice/' + result.task_id)
    } catch (cause) { toast.error(getApiErrorMessage(cause, '练习暂时无法打开，请重试。')) }
    finally { setOpeningPractice(false) }
  }

  const seed = async () => {
    setSeeding(true)
    try {
      const res = await seedDemoWorkspace()
      toast.success(res.already_seeded ? '示例数据已经在你的工作台里了' : '示例学习闭环已准备好', {
        description: '从「今天」开始，按复习、任务、专注、复盘的顺序走一遍。',
      })
      await qc.invalidateQueries()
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
      onOpenChange={value => value ? setOpen(true) : close()}
      width={44}
      title={<span className="mx-serif">先跑通一个学习闭环</span>}
      description="启问不是一个聊天框。它把资料、计划、专注和复盘连起来，每条建议都能追溯到你自己的学习记录。"
    >
      {connectingAI ? (
        <ConnectAIPanel onSkip={() => setConnectingAI(false)}
          onConnected={() => go('/?draft=' + encodeURIComponent(learningGoal.trim()))} />
      ) : <>
      <div className={s.firstPractice}>
        <div><strong>{tr('先用一道样题试试')}</strong>
          <p>{tr('用检索样题建一个练习目标，无需模型 Key。答完就能查看原答和下一步。')}</p></div>
        <Button variant="primary" loading={openingPractice} disabled={finishing || seeding}
          onClick={() => void practice()}>{tr('开始第一题')}</Button>
      </div>
      <div style={{ display: 'grid', gap: 12, marginBottom: 20 }}>
        <Field label="这次想学会什么？" htmlFor="onboarding-goal" hint="写下自己的目标，教练会先了解你的基础，再与你讨论学习方案。">
          <Input id="onboarding-goal" value={learningGoal} maxLength={500}
            onChange={event => setLearningGoal(event.target.value)}
            placeholder="例如：能独立解释数据库索引，并回答面试中的应用题" />
        </Field>
        <Button variant="secondary" disabled={!learningGoal.trim() || openingPractice} onClick={() => {
          if (hasAI) go('/?draft=' + encodeURIComponent(learningGoal.trim()))
          else setConnectingAI(true)
        }}>从这个目标开始</Button>
        <p style={{ margin: 0, fontSize: 13 }}>还没准备好模型 Key？可以先用下面的示例体验。</p>
      </div>
      <ol className={s.loop} role="list">
        {LOOP.map((step, i) => (
          <li key={step.key} className={s.step} data-done={isDone(step.key, done, counts) || undefined}>
            <span className={s.stepIdx} aria-hidden>
              {isDone(step.key, done, counts) ? <Check /> : i + 1}
            </span>
            <span className={s.stepText}>
              <span className={s.stepTitle}>{step.title}</span>
              <span className={s.stepBody}>{step.body}</span>
            </span>
          </li>
        ))}
      </ol>

      <div className={s.paths}>
        <button type="button" className={s.path} data-primary onClick={() => void seed()} disabled={seeding || openingPractice}>
          <span className={s.pathIcon}>
            <Sparkles />
          </span>
          <span className={s.pathText}>
            <span className={s.pathTitle}>{seeding ? '正在准备示例…' : '用示例数据体验一遍'}</span>
            <span className={s.pathBody}>约 1 分钟。自动创建资料、目标、今日计划、错题、卡片和专注记录。</span>
          </span>
          <ArrowRight className={s.pathArrow} />
        </button>
        <button type="button" className={s.path} onClick={() => go('/materials?upload=1')}>
          <span className={s.pathIcon}>
            <Library />
          </span>
          <span className={s.pathText}>
            <span className={s.pathTitle}>从自己的资料开始</span>
            <span className={s.pathBody}>上传后可以生成大纲、目标和每日任务。</span>
          </span>
          <ArrowRight className={s.pathArrow} />
        </button>
        <button type="button" className={s.path} onClick={() => go('/today')}>
          <span className={s.pathIcon}>
            <Compass />
          </span>
          <span className={s.pathText}>
            <span className={s.pathTitle}>直接看今天该做什么</span>
            <span className={s.pathBody}>已有学习数据时，从今日建议和学习记录开始。</span>
          </span>
          <ArrowRight className={s.pathArrow} />
        </button>
      </div>

      <div style={{display:'grid',gap:8,marginTop:16}}>
        <p style={{margin:0}}>{isQuiet ? '已改为安静，只保留晚上的复习提醒。' : isActive ? '教练每天最多主动找你 5 次（积极），没什么要说时不会打扰你。' : '教练每天最多主动找你 3 次（中等），没什么要说时不会打扰你。'}</p>
        {!isQuiet && <Button variant="ghost" size="sm" loading={finishing} onClick={() => void chooseQuiet()}>改成安静</Button>}
        <p style={{margin:0}}>想换个说话风格？在 设置 → 教练与提醒 里选。</p>
      </div>
      <div className={s.foot}>
        <BookOpen aria-hidden />
        <span>
          费曼复述与苏格拉底追问已经融进日常流程：普通提问时教练会适度追问，每天的计划里固定留一段复盘。
        </span>
        <Button variant="ghost" size="sm" loading={finishing} onClick={close}>
          稍后再说
        </Button>
      </div>
      </>}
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
