import { useEffect, useState } from 'react'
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

export function useSourceCodeUrl(): string | null {
  const [url, setUrl] = useState<string | null>(null)
  useEffect(() => {
    let mounted = true
    void getPublicSystemConfig()
      .then(config => {
        if (mounted) setUrl(safeSourceCodeUrl(config.source_code_url))
      })
      .catch(() => {
        // The login page must continue working when a self-hosted backend is unavailable.
        if (mounted) setUrl(null)
      })
    return () => { mounted = false }
  }, [])
  return url
}
