import { Suspense, lazy, useEffect } from 'react'
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import { Toaster, TooltipProvider, toast } from './ui'
import { queryClient } from './app/queryClient'
import { AppShell } from './app/shell/AppShell'
import { useUpdateCheck } from './app/shell/globalBehaviours'
import { useNewVersionPrompt } from './app/useNewVersionPrompt'
import { setNotifySink } from './services/notify'
import { syncEngine } from './sync/SyncEngine'
import { notesSyncAdapter } from './sync/adapters/notesSyncAdapter'
import { goalsSyncAdapter } from './sync/adapters/goalsSyncAdapter'
import { goalTasksSyncAdapter } from './sync/adapters/goalTasksSyncAdapter'
import { ankiCardsSyncAdapter } from './sync/adapters/ankiCardsSyncAdapter'
import { wrongQuestionsSyncAdapter } from './sync/adapters/wrongQuestionsSyncAdapter'
import { useAuthStore } from './stores/authStore'
import { usePomodoroStore } from './stores/pomodoroStore'
import { syncBrowserTimeZone } from './services/browserTimeZone'
import { PomodoroTicker } from './features/focus/PomodoroTicker'
import { AuthGate } from './app/AuthGate'
import { SettingsRedirect } from './app/SettingsRedirect'

// Rebuilt screens (Mnemox UI kit)
const TodayPage = lazy(() => import('./features/today/TodayPage').then(m => ({ default: m.TodayPage })))
const LoginPage = lazy(() => import('./features/auth/LoginPage').then(m => ({ default: m.LoginPage })))
const ResetPasswordPage = lazy(() => import('./features/auth/ResetPasswordPage').then(m => ({ default: m.ResetPasswordPage })))
const VerifyEmailPage = lazy(() => import('./features/auth/VerifyEmailPage').then(m => ({ default: m.VerifyEmailPage })))
const CoachPage = lazy(() => import('./features/coach/CoachPage').then(m => ({ default: m.CoachPage })))
const ReviewPage = lazy(() => import('./features/review/ReviewPage').then(m => ({ default: m.ReviewPage })))
const FocusPage = lazy(() => import('./features/focus/FocusPage').then(m => ({ default: m.FocusPage })))
const NotesPage = lazy(() => import('./features/notes/NotesPage').then(m => ({ default: m.NotesPage })))
const GoalsPage = lazy(() => import('./features/goals/GoalsPage').then(m => ({ default: m.GoalsPage })))
const WrongQuestionsPage = lazy(() => import('./features/wrong/WrongQuestionsPage').then(m => ({ default: m.WrongQuestionsPage })))
const MaterialsPage = lazy(() => import('./features/materials/MaterialsPage').then(m => ({ default: m.MaterialsPage })))
const CardsPage = lazy(() => import('./features/cards/CardsPage').then(m => ({ default: m.CardsPage })))
const MemoryPage = lazy(() => import('./features/memory/MemoryPage').then(m => ({ default: m.MemoryPage })))
const PlansPage = lazy(() => import('./features/plans/PlansPage').then(m => ({ default: m.PlansPage })))
const MasteryPage = lazy(() => import('./features/mastery/MasteryPage').then(m => ({ default: m.MasteryPage })))
const GraphPage = lazy(() => import('./features/graph/GraphPage').then(m => ({ default: m.GraphPage })))
const ReportPage = lazy(() => import('./features/report/ReportPage').then(m => ({ default: m.ReportPage })))
const ProgressPage = lazy(() => import('./features/progress/ProgressPage').then(m => ({ default: m.ProgressPage })))
const TaskPracticePage = lazy(() => import('./features/learning/TaskPracticePage').then(m => ({ default: m.TaskPracticePage })))
const RoadmapPage = lazy(() => import('./features/roadmap/RoadmapPage').then(m => ({ default: m.RoadmapPage })))
const AgentPage = lazy(() => import('./features/agent/AgentPage').then(m => ({ default: m.AgentPage })))
const KnowledgeLabPage = lazy(() => import('./features/knowledgeLab/KnowledgeLabPage').then(m => ({ default: m.KnowledgeLabPage })))
const ConsentPage = lazy(() => import('./features/oauth/ConsentPage').then(m => ({ default: m.ConsentPage })))
const PrivacyPage = lazy(() => import('./features/legal/PrivacyPage').then(m => ({ default: m.PrivacyPage })))

// Route services' notifications into the new toast system.
setNotifySink((level, text) => {
  if (level === 'error') toast.error(text)
  else if (level === 'warning') toast.warning(text)
  else if (level === 'success') toast.success(text)
  else toast.info(text)
})

function ScrollReset() {
  const { pathname } = useLocation()
  useEffect(() => {
    document.getElementById('mx-scroll')?.scrollTo({ top: 0 })
  }, [pathname])
  return null
}

function App() {
  const isAuthenticated = useAuthStore(st => st.isAuthenticated)
  const userId = useAuthStore(st => st.user?.id)
  const refreshPomodoroRecords = usePomodoroStore(st => st.refreshRecordsFromBackend)

  useEffect(() => {
    syncEngine.registerAdapter(notesSyncAdapter)
    syncEngine.registerAdapter(goalsSyncAdapter)
    syncEngine.registerAdapter(goalTasksSyncAdapter)
    syncEngine.registerAdapter(ankiCardsSyncAdapter)
    syncEngine.registerAdapter(wrongQuestionsSyncAdapter)
  }, [])

  useEffect(() => {
    if (isAuthenticated) {
      syncEngine.start(true)
      void refreshPomodoroRecords()
    } else {
      syncEngine.stop()
      queryClient.clear()
    }
    return () => syncEngine.stop()
  }, [isAuthenticated, userId, refreshPomodoroRecords])

  useEffect(() => {
    if (!isAuthenticated || !userId) return
    const syncIfVisible = () => {
      if (document.visibilityState === 'visible') void syncBrowserTimeZone(userId)
    }
    document.addEventListener('visibilitychange', syncIfVisible)
    window.addEventListener('focus', syncIfVisible)
    return () => {
      document.removeEventListener('visibilitychange', syncIfVisible)
      window.removeEventListener('focus', syncIfVisible)
    }
  }, [isAuthenticated, userId])

  useUpdateCheck(isAuthenticated)
  useNewVersionPrompt()

  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <BrowserRouter>
          <PomodoroTicker />
          <ScrollReset />
          <Routes key={userId ?? 'guest'}>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/reset-password" element={<ResetPasswordPage />} />
            <Route path="/verify-email" element={<VerifyEmailPage />} />
            <Route path="/privacy" element={<PrivacyPage />} />
            {/* Standalone: approving a connection must not happen inside the app chrome. */}
            <Route path="/oauth/consent" element={<AuthGate><Suspense fallback={null}><ConsentPage /></Suspense></AuthGate>} />
            <Route element={<AuthGate><AppShell /></AuthGate>}>
              <Route path="/today" element={<TodayPage />} />
              <Route path="/dashboard" element={<Navigate to="/today" replace />} />
              <Route path="/" element={<CoachPage />} />
              <Route path="/conversations/:conversationId" element={<CoachPage />} />
              <Route path="/pomodoro" element={<FocusPage />} />
              <Route path="/wrong-questions" element={<WrongQuestionsPage />} />
              <Route path="/review" element={<ReviewPage />} />
              <Route path="/goals" element={<GoalsPage />} />
              <Route path="/notes" element={<NotesPage />} />
              <Route path="/materials" element={<MaterialsPage />} />
              <Route path="/memory" element={<MemoryPage />} />
              <Route path="/mastery" element={<MasteryPage />} />
              <Route path="/graph" element={<GraphPage />} />
              <Route path="/progress" element={<ProgressPage />} />
              <Route path="/practice/:taskId" element={<TaskPracticePage />} />
              <Route path="/roadmap" element={<RoadmapPage />} />
              <Route path="/profile" element={<Navigate to="/eda#profile" replace />} />
              <Route path="/prompts" element={<SettingsRedirect section="prompts" />} />
              <Route path="/eda" element={<ReportPage />} />
              <Route path="/intervention" element={<Navigate to="/eda?tab=intervention" replace />} />
              <Route path="/agent" element={<AgentPage />} />
              <Route path="/anki" element={<CardsPage />} />
              <Route path="/plans" element={<PlansPage />} />
              <Route path="/knowledge-lab" element={<KnowledgeLabPage />} />
            </Route>
            <Route path="*" element={<Navigate to="/today" replace />} />
          </Routes>
        </BrowserRouter>
        <Toaster />
      </TooltipProvider>
    </QueryClientProvider>
  )
}

export default App
