import type { DesktopUpdateState } from './desktopUpdater'
import type { SystemUpdateInfo } from './systemApi'

const desktopUpdatePhasesWithVersion = new Set<DesktopUpdateState['phase']>([
  'available',
  'downloading',
  'downloaded',
])

export function isDesktopUpdateAvailable(state?: DesktopUpdateState | null): boolean {
  return state?.phase === 'available'
}

export function hasDownloadableUpdate(
  systemInfo?: SystemUpdateInfo | null,
  desktopState?: DesktopUpdateState | null,
): boolean {
  return Boolean(systemInfo?.has_update || isDesktopUpdateAvailable(desktopState))
}

export function hasDirectDownloadUrl(systemInfo?: SystemUpdateInfo | null): boolean {
  return Boolean(systemInfo?.download_url?.trim())
}

export function safeHttpsExternalUrl(raw?: string | null): string | null {
  const value = (raw ?? '').trim()
  if (!value) return null
  try {
    const parsed = new URL(value)
    if (parsed.protocol !== 'https:' || !parsed.hostname || parsed.username || parsed.password) {
      return null
    }
    return parsed.toString()
  } catch {
    return null
  }
}

export function getUpdateOpenUrl(systemInfo?: SystemUpdateInfo | null): string | null {
  return safeHttpsExternalUrl(systemInfo?.download_url) || safeHttpsExternalUrl(systemInfo?.release_page)
}

export function getDisplayedLatestVersion(
  systemInfo?: SystemUpdateInfo | null,
  desktopState?: DesktopUpdateState | null,
): string | null {
  if (
    desktopState?.version &&
    desktopUpdatePhasesWithVersion.has(desktopState.phase)
  ) {
    return desktopState.version
  }
  return systemInfo?.latest_version || null
}

export function getDisplayedReleaseNotes(
  systemInfo?: SystemUpdateInfo | null,
  desktopState?: DesktopUpdateState | null,
): string | null {
  if (
    desktopState?.releaseNotes &&
    desktopUpdatePhasesWithVersion.has(desktopState.phase)
  ) {
    return desktopState.releaseNotes
  }
  return systemInfo?.release_notes || null
}
