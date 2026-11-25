import { useQuery } from '@tanstack/react-query'
import { getPublicSystemConfig } from '../services/systemApi'

/** Reject non-http(s) destinations from deployment configuration. */
export function safeSourceCodeUrl(value: string): string | null {
  try {
    const url = new URL(value)
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : null
  } catch {
    return null
  }
}

/** Shared public-config cache for login and Settings -> System. */
export function usePublicConfig() {
  return useQuery({
    queryKey: ['system', 'public-config'],
    queryFn: getPublicSystemConfig,
    staleTime: 60 * 60_000,
    retry: false,
  })
}

export function useSourceCodeUrl(): string | null {
  const publicConfig = usePublicConfig()
  return safeSourceCodeUrl(publicConfig.data?.source_code_url ?? '')
}
