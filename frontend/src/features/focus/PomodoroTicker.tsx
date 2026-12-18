import { useEffect, useRef } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { getLocale } from '../../i18n'
import { toast } from '../../ui/toast'
import { signalFocusCompletion } from './focusFeedback'
import { syncPomodoroFromStorageEvent, usePomodoroStore } from '../../stores/pomodoroStore'

export function PomodoroTicker() {
  const navigate = useNavigate()
  const location = useLocation()
  const completion = usePomodoroStore(s => s.pendingCompletion)
  const soundEnabled = usePomodoroStore(s => s.soundEnabled)
  const signaled = useRef<string | null>(null)
  useEffect(() => {
    if (!completion || signaled.current === completion.id) return
    signaled.current = completion.id
    void signalFocusCompletion(completion, soundEnabled)
    if (location.pathname !== '/pomodoro') {
      const en = getLocale() === 'en-US'
      toast.success(en ? `${completion.duration}-minute focus done` : `完成 ${completion.duration} 分钟专注`, {
        description: completion.taskName, actions: [{ label: en ? 'Take a look' : '去看看', onClick: () => navigate('/pomodoro') }],
      })
    }
  }, [completion, soundEnabled, location.pathname, navigate])
  const isRunning = usePomodoroStore((s) => s.isRunning)
  const isPaused = usePomodoroStore((s) => s.isPaused)
  const tick = usePomodoroStore((s) => s.tick)

  useEffect(() => {
    if (!isRunning || isPaused) return
    tick()
    const timer = window.setInterval(tick, 1000)
    return () => window.clearInterval(timer)
  }, [isRunning, isPaused, tick])

  useEffect(() => {
    const handleVisibilityChange = () => {
      if (!document.hidden) {
        tick()
      }
    }
    const handleStorage = (event: StorageEvent) => {
      if (!syncPomodoroFromStorageEvent(event)) return
      const synced = usePomodoroStore.getState().pendingCompletion
      if (synced) {
        signaled.current = synced.id
      }
    }
    document.addEventListener('visibilitychange', handleVisibilityChange)
    window.addEventListener('focus', tick)
    window.addEventListener('storage', handleStorage)
    return () => {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
      window.removeEventListener('focus', tick)
      window.removeEventListener('storage', handleStorage)
    }
  }, [tick])

  return null
}
