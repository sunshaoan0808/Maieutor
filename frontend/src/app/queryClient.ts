import { QueryClient } from '@tanstack/react-query'
import { ApiRequestError } from '../services/apiClient'
import { installQueryPersistence } from './queryPersist'

/**
 * Server-state cache for rebuilt screens. Offline-first modules (notes, goals,
 * tasks, cards, wrong questions) keep reading from IndexedDB via Dexie hooks.
 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,
      gcTime: 15 * 60_000,
      // Hydrated snapshots stay on screen and are revalidated on their own
      // stale schedule; focusing the window is not a reason to refetch the
      // whole first screen. Queries that truly need focus refresh opt in
      // explicitly at their call site.
      refetchOnWindowFocus: false,
      retry: (count, error) => {
        if (error instanceof ApiRequestError && error.status && error.status < 500) return false
        return count < 2
      },
    },
    mutations: {
      retry: false,
    },
  },
})

// Keep the production app's cache warm across reloads. Tests import this module
// for `qk`; installing listeners there would leak storage writes between cases,
// so tests opt in by calling `installQueryPersistence` with their own client.
if (import.meta.env.MODE !== 'test') {
  installQueryPersistence(queryClient)
}

/** Query keys shared across screens so invalidation stays consistent. */
export const qk = {
  dayProgress: ['day-progress'] as const,
  dashboard: ['learning', 'dashboard'] as const,
  goalContext: (goalId?: number) => ['agent', 'goal-context', goalId ?? 'active'] as const,
  brief: (llm = false) => ['agent', 'brief', llm] as const,
  dailyTasks: (day: string) => ['goals', 'daily', day] as const,
  goals: ['goals'] as const,
  courses: ['courses'] as const,
  lesson: (chapterId: number, goalId?: number) => ['lesson', chapterId, goalId ?? 0] as const,
  lessonTutor: (chapterId: number) => ['lesson', 'tutor', chapterId] as const,
  latestQuiz: (chapterId: number) => ['lesson', 'latest-quiz', chapterId] as const,
  nextAction: ['next-action'] as const,
  currentStudySession: ['study-sessions', 'current'] as const,
  reviewDue: ['review', 'due-count'] as const,
  reviewTasks: (scope: string, type: string) => ['review', 'tasks', scope, type] as const,
  masteryMap: ['learning', 'mastery-map'] as const,
  memoryCandidates: ['agent', 'memory', 'candidates'] as const,
  memories: ['memory', 'list'] as const,
  memoryConflicts: ['memory', 'conflicts'] as const,
  memoryCompaction: ['memory', 'compaction'] as const,
  coreProfile: ['agent', 'memory', 'core-profile'] as const,
  coachNudges: ['coach', 'nudges'] as const,
  coachInsights: (status: string = 'active') => ['coach', 'insights', status] as const,
  coachPreferences: ['coach', 'preferences'] as const,
  coachPersonas: ['coach', 'personas'] as const,
  conversations: (search = '', projectId?: number) => ['conversations', search, projectId ?? 'all'] as const,
  sidebarRecentConversations: ['conversations', 'sidebar', 'recent'] as const,
  conversation: (id: number) => ['conversation', id] as const,
  projects: ['chat-projects'] as const,
  motivation: ['motivation', 'current'] as const,
  onboarding: ['system', 'onboarding'] as const,
  profile: ['profile'] as const,
  pomodoroDaily: (days: number) => ['pomodoro', 'daily', days] as const,
  providers: ['ai-settings', 'providers'] as const,
  materials: ['materials'] as const,
  materialSortPreferences: ['materials', 'sort-preferences'] as const,
  questionSources: (materialId: number, chapterId?: number | null) =>
    ['question-distillation', 'sources', materialId, chapterId ?? 'all'] as const,
  examPatternMap: (scope: { folderPath?: string | null; materialId?: number | null }) =>
    ['question-distillation', 'p1', 'pattern-map', scope.folderPath ?? '', scope.materialId ?? 'all'] as const,
  p1BehaviorSummary: (skillKey?: string | null) =>
    ['question-distillation', 'p1', 'behavior-summary', skillKey ?? 'all'] as const,
  wrongQuestions: ['wrong-questions'] as const,
  intervention: ['interventions', 'daily'] as const,
}

/** Refresh server facts after learning actions, including the daily recap. */
export function invalidateToday(client: QueryClient = queryClient) {
  return Promise.all([
    ['learning'], ['goals'], ['agent', 'goal-context'], ['day-progress'],
    ['review'], ['study-sessions'], ['pomodoro'], ['courses'], ['next-action'],
  ].map(queryKey => client.invalidateQueries({ queryKey })))
}
