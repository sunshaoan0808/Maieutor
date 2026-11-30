import { useEffect, useMemo } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocaleStore } from '../../i18n'
import { listAIIssues } from '../../services/aiIssuesApi'
import { captureApiSession } from '../../services/sessionScope'
import { useAuthStore } from '../../stores/authStore'

export function aiIssuesKeyPrefix(owner: number | null | undefined) {
  return ['ai-issues', owner] as const
}

export function aiIssuesKey(owner: number | null | undefined, locale: string) {
  return ['ai-issues', owner, locale] as const
}

export function useAIIssues({ enabled = true, poll = false } = {}) {
  const owner = useAuthStore(state => state.isAuthenticated ? state.user?.id : undefined)
  const locale = useLocaleStore(state => state.locale)
  const client = useQueryClient()
  const scope = useMemo(() => captureApiSession(), [owner])
  const queryKey = aiIssuesKey(owner, locale)
  const active = owner !== undefined && scope.userId === owner && !scope.signal.aborted

  useEffect(() => {
    if (owner === undefined || scope.userId !== owner) return
    const clear = () => client.removeQueries({ queryKey: aiIssuesKeyPrefix(owner) })
    if (scope.signal.aborted) clear()
    else scope.signal.addEventListener('abort', clear, { once: true })
    return () => scope.signal.removeEventListener('abort', clear)
  }, [client, owner, scope])

  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => listAIIssues(owner!, scope, signal),
    enabled: active && enabled,
    staleTime: 15_000,
    retry: false,
    retryOnMount: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchOnMount: false,
    refetchIntervalInBackground: false,
    refetchInterval: query => {
      if (!poll || query.state.status === 'error') return false
      return query.state.data?.items.some(issue => issue.status === 'retrying') ? 15_000 : 60_000
    },
  })

  return { query, queryKey, scope, owner, active, items: active ? query.data?.items ?? [] : [] }
}
