// Test-only entry. selftest-feedback.mjs builds this into a disposable loopback app.
import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, useLocation, useNavigate } from 'react-router-dom'
import '/src/design/tokens.css'
import '/src/design/base.css'
import '/src/index.css'
import { queryClient } from '/src/app/queryClient'
import { useAuthStore } from '/src/stores/authStore'
import { setApiSessionUser } from '/src/services/sessionScope'
import { openStudyDatabase } from '/src/db/studyDb'
import { getLocale, useLocaleStore } from '/src/i18n'
import { Toaster, TooltipProvider, Button } from '/src/ui'
import { StudyBar } from '/src/features/materials/StudyBar'
import { studyTaskRoute } from '/src/services/studyEntry'
import { ChapterQuizDialog } from '/src/features/learning/ChapterQuizDialog'
import { ReviewPage } from '/src/features/review/ReviewPage'
import { DayProgressCard } from '/src/features/today/DayProgressCard'
import { DayCompletionFeedback } from '/src/features/today/DayCompletionFeedback'
import { notifyTaskCompleted } from '/src/services/dailyFeedbackApi'
import { PracticeFeedback } from '/src/features/coach/PracticeFeedback'
import { usePomodoroStore, switchPomodoroAccount } from '/src/stores/pomodoroStore'
import { PomodoroTicker } from '/src/features/focus/PomodoroTicker'
import { FocusCompletionDialog } from '/src/features/focus/FocusCompletionDialog'

const params = new URLSearchParams(location.search)
const scenario = params.get('scenario') || 'study'
const locale = params.get('locale') === 'en-US' ? 'en-US' : 'zh-CN'
useLocaleStore.getState().setLocale(locale)
await openStudyDatabase({ id: 91001, created_at: '2026-01-01T00:00:00Z' })
setApiSessionUser(91001)
useAuthStore.setState({ user: { id: 91001, username: 'Feedback learner', locale,
  email: 'feedback@example.invalid', created_at: '2026-01-01T00:00:00Z' },
  isAuthenticated: true, isLoading: false })
queryClient.setDefaultOptions({ queries: { retry: false, staleTime: 0 }, mutations: { retry: false } })
usePomodoroStore.setState({ soundEnabled: false })
await switchPomodoroAccount(91001, '2026-01-01T00:00:00Z')

function Harness() {
  const navigate = useNavigate()
  const location = useLocation()
  const [quizOpen, setQuizOpen] = useState(true)
  const [language, setLanguage] = useState(locale)
  const completion = usePomodoroStore(s => s.pendingCompletion)
  const remaining = usePomodoroStore(s => s.remainingTime)
  const en = language === 'en-US'
  const [started, setStarted] = useState(false)
  const flipLocale = () => {
    const next = getLocale() === 'en-US' ? 'zh-CN' : 'en-US'
    useLocaleStore.getState().setLocale(next); setLanguage(next)
  }
  return <main style={{ maxWidth: 900, margin: '0 auto', padding: 12 }}>
    <header style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginBottom: 16 }}>
      <span>Feedback acceptance</span><Button data-testid="language" onClick={flipLocale}>中文 / English</Button>
    </header>
    <output data-testid="location" style={{ overflowWrap: 'anywhere' }}>{location.pathname + location.search}</output>
    {scenario === 'study' && <>
      {!started ? <Button data-testid="study-start" onClick={() => {
        navigate(studyTaskRoute({ id: 101, task_type: 'learn', chapter_id: 11, material_id: 1 }))
        setStarted(true)
      }}>{en ? 'Start learning' : '开始学习'}</Button>
      : <><h1>{en ? 'Vectors' : '向量'}</h1><StudyBar taskId={101} materialId={1} chapterId={11} /></>}
    </>}
    {scenario === 'quiz' && <ChapterQuizDialog open={quizOpen} onOpenChange={setQuizOpen} chapterId={11} />}
    {scenario === 'review' && <ReviewPage />}
    {scenario.startsWith('daily') && <>
      <Button data-testid="complete-last" onClick={notifyTaskCompleted}>{en ? 'Complete last task' : '完成最后一件事'}</Button>
      <DayProgressCard nextTitle="Vectors" /><DayCompletionFeedback />
    </>}
    {scenario === 'coach' && <PracticeFeedback records={[{ recorded: true, event_id: 77,
      evidence_id: 88, verdict: 'partial', concept_name: 'Dot product', mastery_before: null,
      mastery_after: null, mastery_reason: 'evidence_insufficient' }]} />}
    {scenario === 'focus' && <>
      <PomodoroTicker />
      <Button data-testid="focus-start" onClick={() => usePomodoroStore.getState().startTimer('Vectors', 1, 101)}>
        {en ? 'Start one minute' : '开始一分钟'}
      </Button>
      <p data-testid="focus-remaining">{remaining}</p>
      {completion && <FocusCompletionDialog record={completion} />}
    </>}
    <Toaster />
  </main>
}
createRoot(document.getElementById('root')).render(
  <QueryClientProvider client={queryClient}><TooltipProvider><BrowserRouter><Harness /></BrowserRouter></TooltipProvider></QueryClientProvider>)
