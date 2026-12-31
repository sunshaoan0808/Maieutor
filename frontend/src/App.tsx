import { Suspense, lazy, useEffect, useState } from 'react'
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import { Spinner, TooltipProvider } from './ui/controls'
import { Toaster, toast } from './ui/toast'
import { queryClient } from './app/queryClient'
import { useUpdateCheck } from './app/shell/globalBehaviours'
import { AppUpdatePrompt } from './app/shell/AppUpdatePrompt'
import { useNewVersionPrompt } from './app/useNewVersionPrompt'
import { setNotifySink } from './services/notify'
import { requestSyncStop } from './sync/syncBridge'
import { useAuthStore } from './stores/authStore'
import { usePomodoroStore } from './stores/pomodoroStore'
import { useLocaleStore } from './i18n'
import { syncBrowserTimeZone } from './services/browserTimeZone'
import { PomodoroTicker } from './features/focus/PomodoroTicker'
import { AuthGate } from './app/AuthGate'
import { SettingsRedirect } from './app/SettingsRedirect'
import { LegacyCourseRedirect } from './app/LegacyCourseRedirect'
import { AiBudgetGuard } from './features/settings/AiBudgetGuard'
import { shouldShowWebFolioIntro, subscribeFolioReplay } from './features/onboarding/folioIntroState'

// Rebuilt screens (Mnemox UI kit)
const LoginPage = lazy(() => import('./features/auth/LoginPage').then(m => ({ default: m.LoginPage })))
const FolioIntroHost = lazy(() => import('./features/onboarding/FolioIntro').then(m => ({ default: m.FolioIntroHost })))
const AppShell = lazy(() => import('./app/shell/AppShell').then(m => ({ default: m.AppShell })))

function FolioIntroGate() {
  const location = useLocation()
  const [open, setOpen] = useState(() => shouldShowWebFolioIntro(location.pathname, location.search))
  const [replayKey, setReplayKey] = useState(0)

  useEffect(() => subscribeFolioReplay(() => {
    setReplayKey(k => k + 1)
    setOpen(true)
  }), [])

  useEffect(() => {
    if (shouldShowWebFolioIntro(location.pathname, location.search)) setOpen(true)
  }, [location.pathname, location.search])

  if (!open) return null
  return (
    <Suspense fallback={null}>
      <FolioIntroHost replayKey={replayKey} />
    </Suspense>
  )
}
const TodayPage = lazy(() => import('./features/today/TodayPage').then(m => ({ default: m.TodayPage })))
const ResetPasswordPage = lazy(() => import('./features/auth/ResetPasswordPage').then(m => ({ default: m.ResetPasswordPage })))
const DesktopHandoffPage = lazy(() => import('./features/auth/DesktopHandoffPage').then(m => ({ default: m.DesktopHandoffPage })))
const VerifyEmailPage = lazy(() => import('./features/auth/VerifyEmailPage').then(m => ({ default: m.VerifyEmailPage })))
const CoachPage = lazy(() => import('./features/coach/CoachPage').then(m => ({ default: m.CoachPage })))
const ReviewPage = lazy(() => import('./features/review/ReviewPage').then(m => ({ default: m.ReviewPage })))
const FocusPage = lazy(() => import('./features/focus/FocusPage').then(m => ({ default: m.FocusPage })))
const NotesPage = lazy(() => import('./features/notes/NotesPage').then(m => ({ default: m.NotesPage })))
const WrongQuestionsPage = lazy(() => import('./features/wrong/WrongQuestionsPage').then(m => ({ default: m.WrongQuestionsPage })))
const MaterialsPage = lazy(() => import('./features/materials/MaterialsPage').then(m => ({ default: m.MaterialsPage })))
const CoursesPage = lazy(() => import('./features/courses/CoursesPage').then(m => ({ default: m.CoursesPage })))
const CourseDetailPage = lazy(() => import('./features/courses/CourseDetailPage').then(m => ({ default: m.CourseDetailPage })))
const LessonPage = lazy(() => import('./features/lesson/LessonPage').then(m => ({ default: m.LessonPage })))
const CardsPage = lazy(() => import('./features/cards/CardsPage').then(m => ({ default: m.CardsPage })))
const MemoryPage = lazy(() => import('./features/memory/MemoryPage').then(m => ({ default: m.MemoryPage })))
const LearnerDnaPage = lazy(() => import('./features/dna/LearnerDnaPage').then(m => ({ default: m.LearnerDnaPage })))
const MasteryPage = lazy(() => import('./features/mastery/MasteryPage').then(m => ({ default: m.MasteryPage })))
const GraphPage = lazy(() => import('./features/graph/GraphPage').then(m => ({ default: m.GraphPage })))
const ReportPage = lazy(() => import('./features/report/ReportPage').then(m => ({ default: m.ReportPage })))
const ProgressPage = lazy(() => import('./features/progress/ProgressPage').then(m => ({ default: m.ProgressPage })))
const TaskPracticePage = lazy(() => import('./features/learning/TaskPracticePage').then(m => ({ default: m.TaskPracticePage })))
const AgentPage = lazy(() => import('./features/agent/AgentPage').then(m => ({ default: m.AgentPage })))
const KnowledgeLabPage = lazy(() => import('./features/knowledgeLab/KnowledgeLabPage').then(m => ({ default: m.KnowledgeLabPage })))
const ConsentPage = lazy(() => import('./features/oauth/ConsentPage').then(m => ({ default: m.ConsentPage })))
const PrivacyPage = lazy(() => import('./features/legal/PrivacyPage').then(m => ({ default: m.PrivacyPage })))
const LandingPage = lazy(() => import('./features/landing/LandingPage').then(m => ({ default: m.LandingPage })))
const GroupChatPage = lazy(() => import('./features/recess/GroupChatPage').then(m => ({ default: m.GroupChatPage })))
const WorldsPage = lazy(() => import('./features/worlds/WorldsPage'))
const NuwaPage = lazy(() => import('./features/worlds/NuwaPage'))
const AgoraPage = lazy(() => import('./features/agora/AgoraPage'))

function AgoraRoute() {
  const navigate = useNavigate()
  return <AgoraPage onOpenWorlds={() => navigate('/worlds')} />
}

function GroupChatRoute() {
  const location = useLocation()
  const chapterId = Number(new URLSearchParams(location.search).get('chapter') || '0')
  return <GroupChatPage chapterId={Number.isFinite(chapterId) ? chapterId : 0} />
}

function WorldsRoute() {
  const navigate = useNavigate()
  return <WorldsPage onOpenNuwa={worldId => navigate(`/worlds/${worldId}/nuwa`)} />
}

function NuwaRoute() {
  const { worldId } = useParams()
  const id = Number(worldId)
  if (!Number.isFinite(id) || id <= 0) return <Navigate to="/worlds" replace />
  return (
    <>
      <Link
        to="/worlds"
        style={{
          display: 'inline-block',
          margin: '16px 0 0 20px',
          fontSize: 13,
          color: 'var(--mx-text-3)',
          textDecoration: 'none',
        }}
      >
        ← 世界
      </Link>
      <NuwaPage worldId={id} />
    </>
  )
}

// Route services' notifications into the new toast system.
setNotifySink((level, text) => {
  if (level === 'error') toast.error(text)
  else if (level === 'warning') toast.warning(text)
  else if (level === 'success') toast.success(text)
  else toast.info(text)
})

function ScrollReset() {
  const { pathname, search } = useLocation()
  useEffect(() => {
    document.getElementById('mx-scroll')?.scrollTo({ top: 0 })
  }, [pathname])
  useEffect(() => {
    const params = new URLSearchParams(search)
    const demoCode = params.get('demo')?.trim()
    if (demoCode) {
      try {
        sessionStorage.setItem('maieutor:demo_code', demoCode)
      } catch {
        // Ignore storage errors in restricted browsing modes.
      }
      if (pathname !== '/login') {
        params.delete('demo')
        const qs = params.toString()
        window.history.replaceState(window.history.state, '', `${pathname}${qs ? `?${qs}` : ''}`)
      }
    }
  }, [pathname, search])
  return null
}

/** Legacy /mastery deep links route cleanly into Learning Map or Knowledge Nebula, while preserving guided practice flows. */
export function MasteryRedirect() {
  const { search } = useLocation()
  const sp = new URLSearchParams(search)
  if (sp.get('practice') || sp.get('coach_attempt') || sp.get('practice_done')) return <MasteryPage />
  const concept = sp.get('concept')
  if (concept) return <Navigate to={`/graph?concept=${encodeURIComponent(concept)}`} replace />
  if (sp.get('view') === 'concepts') return <Navigate to="/graph?focus=pending" replace />
  return <Navigate to="/roadmap?tab=materials" replace />
}

/** Legacy query links (/?ask=..., /?material_id=...&reader=1) belong to the coach workspace. */
export function RootRedirect() {
  const { search } = useLocation()
  if (search && search !== '?') return <Navigate to={`/coach${search}`} replace />
  return <Navigate to="/today" replace />
}

/** Legacy /materials/{id} deep links open the reader through the library route. */
export function MaterialDeepLink() {
  const { materialId } = useParams()
  const { search } = useLocation()
  if (!materialId) return <Navigate to="/materials" replace />
  const page = new URLSearchParams(search).get('page')
  const query = new URLSearchParams({ id: materialId })
  if (page) query.set('page', page)
  return <Navigate to={`/materials?${query.toString()}`} replace />
}

/** Internal Agent debug workbench redirects to /today unless ?dev=1 is passed. */
export function AgentRouteGate() {
  const { search } = useLocation()
  if (new URLSearchParams(search).get('dev') === '1') return <AgentPage />
  return <Navigate to="/today" replace />
}

/** Dogfooding Knowledge Lab redirects to /graph unless ?dev=1 is passed. */
export function KnowledgeLabRouteGate() {
  const { search } = useLocation()
  if (new URLSearchParams(search).get('dev') === '1') return <KnowledgeLabPage />
  return <Navigate to="/graph" replace />
}

function AppBootFallback() {
  return (
    <div
      role="status"
      aria-label="正在加载"
      style={{
        display: 'grid',
        placeItems: 'center',
        minHeight: '100dvh',
        background: 'var(--mx-canvas)',
        color: 'var(--mx-text-3)',
      }}
    >
      <Spinner size={18} />
    </div>
  )
}

function App() {
  // Subscribe at the root so in-place locale switches re-render every mounted
  // route without remounting or discarding unsaved drafts.
  useLocaleStore(st => st.locale)
  useLocaleStore(st => st.catalogVersion)
  const isAuthenticated = useAuthStore(st => st.isAuthenticated)
  const userId = useAuthStore(st => st.user?.id)
  const refreshPomodoroRecords = usePomodoroStore(st => st.refreshRecordsFromBackend)

  useEffect(() => {
    if (!isAuthenticated) {
      requestSyncStop()
      queryClient.clear()
      return
    }
    void refreshPomodoroRecords()
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let idleId: number | undefined
    let started = false
    const begin = () => {
      if (cancelled || started) return
      started = true
      void import('./sync/lazyRuntime')
        .then(({ startSyncRuntime }) => {
          if (!cancelled) return startSyncRuntime()
        })
        .catch(() => {})
    }
    const schedule = () => {
      timer = setTimeout(() => {
        const win = window as Window & {
          requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number
        }
        if (typeof win.requestIdleCallback === 'function') {
          idleId = win.requestIdleCallback(begin, { timeout: 2500 })
        } else {
          begin()
        }
      }, 1500)
    }
    if (document.readyState === 'complete') schedule()
    else window.addEventListener('load', schedule, { once: true })
    return () => {
      cancelled = true
      window.removeEventListener('load', schedule)
      if (timer) clearTimeout(timer)
      if (idleId !== undefined && typeof window.cancelIdleCallback === 'function') {
        window.cancelIdleCallback(idleId)
      }
      requestSyncStop()
    }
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

  useUpdateCheck(isAuthenticated, userId)
  useNewVersionPrompt()

  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <BrowserRouter>
          <PomodoroTicker />
          <ScrollReset />
          <AiBudgetGuard />
          <FolioIntroGate />
          <Suspense fallback={<AppBootFallback />}>
            <Routes key={userId ?? 'guest'}>
              <Route path="/welcome" element={<LandingPage />} />
              <Route path="/login" element={<LoginPage />} />
              <Route path="/auth/desktop" element={<DesktopHandoffPage />} />
              <Route path="/reset-password" element={<ResetPasswordPage />} />
              <Route path="/verify-email" element={<VerifyEmailPage />} />
              <Route path="/privacy" element={<PrivacyPage />} />
              {/* Standalone: approving a connection must not happen inside the app chrome. */}
              <Route path="/oauth/consent" element={<AuthGate><Suspense fallback={null}><ConsentPage /></Suspense></AuthGate>} />
              <Route element={<AuthGate><AppShell /></AuthGate>}>
                <Route path="/today" element={<TodayPage />} />
                <Route path="/dashboard" element={<Navigate to="/today" replace />} />
                <Route path="/" element={<RootRedirect />} />
                <Route path="/coach" element={<CoachPage />} />
                <Route path="/courses" element={<CoursesPage />} />
                <Route path="/courses/:goalId" element={<CourseDetailPage />} />
                <Route path="/lesson/:goalId/:chapterId" element={<LessonPage />} />
                <Route path="/conversations/:conversationId" element={<CoachPage />} />
                <Route path="/pomodoro" element={<FocusPage />} />
                <Route path="/wrong-questions" element={<WrongQuestionsPage />} />
                <Route path="/review" element={<ReviewPage />} />
                <Route path="/goals" element={<LegacyCourseRedirect tab="learn" />} />
                <Route path="/notes" element={<NotesPage />} />
                <Route path="/materials" element={<MaterialsPage />} />
                <Route path="/materials/:materialId" element={<MaterialDeepLink />} />
                <Route path="/dna" element={<LearnerDnaPage />} />
                <Route path="/memory" element={<MemoryPage />} />
                <Route path="/mastery" element={<MasteryRedirect />} />
                <Route path="/graph" element={<GraphPage />} />
                <Route path="/progress" element={<ProgressPage />} />
                <Route path="/practice/:taskId" element={<TaskPracticePage />} />
                <Route path="/roadmap" element={<LegacyCourseRedirect tab="roadmap" />} />
                <Route path="/profile" element={<Navigate to="/eda#profile" replace />} />
                <Route path="/prompts" element={<SettingsRedirect section="prompts" />} />
                <Route path="/eda" element={<ReportPage />} />
                <Route path="/intervention" element={<Navigate to="/eda?tab=intervention" replace />} />
                <Route path="/agent" element={<AgentRouteGate />} />
                <Route path="/anki" element={<CardsPage />} />
                <Route path="/plans" element={<LegacyCourseRedirect tab="plan" />} />
                <Route path="/knowledge-lab" element={<KnowledgeLabRouteGate />} />
                <Route path="/recess/group" element={<GroupChatRoute />} />
                <Route path="/worlds" element={<WorldsRoute />} />
                <Route path="/agora" element={<AgoraRoute />} />
                <Route path="/worlds/:worldId/nuwa" element={<NuwaRoute />} />
              </Route>
              <Route path="*" element={<Navigate to="/today" replace />} />
            </Routes>
          </Suspense>
        </BrowserRouter>
        <Toaster />
        <AppUpdatePrompt authenticated={isAuthenticated} />
      </TooltipProvider>
    </QueryClientProvider>
  )
}

export default App
