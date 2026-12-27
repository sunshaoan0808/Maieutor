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

const HTML_ENTITY_MAP: Record<string, string> = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
  '&apos;': "'",
  '&nbsp;': ' ',
}

function decodeHtmlEntities(input: string): string {
  return input.replace(/&(amp|lt|gt|quot|#39|apos|nbsp);/gi, match => {
    return HTML_ENTITY_MAP[match.toLowerCase()] ?? match
  })
}

function isReleaseBoilerplateLine(line: string, latestVersion?: string | null): boolean {
  const normalized = line.trim()
  if (!normalized) return true
  if (/^(发布时间|不替你学|本次重点修复|本次更新)/u.test(normalized)) {
    return true
  }
  const versionNorm = (latestVersion ?? '').trim().replace(/^v/i, '')
  const strippedAppPrefix = normalized
    .replace(/^(?:启问\s*)?(?:maieutor|mnemox)?\s*/i, '')
    .trim()
  if (/^v?\d+\.\d+\.\d+(?:[-+][\w.-]+)?$/i.test(strippedAppPrefix)) {
    return true
  }
  if (versionNorm && (strippedAppPrefix === versionNorm || strippedAppPrefix.toLowerCase() === `v${versionNorm.toLowerCase()}`)) {
    return true
  }
  return false
}

export function formatReleaseSummary(
  rawNotes: string | null | undefined,
  latestVersion?: string | null,
): string | null {
  if (!rawNotes) return null
  const withNewlines = rawNotes
    .replace(/<\/(?:p|h[1-6]|li|div)\s*>/gi, '\n')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<[^>]+>/g, '')

  const decoded = decodeHtmlEntities(withNewlines)
  const lines = decoded
    .split(/\r?\n/)
    .map(line =>
      line
        .replace(/^#+\s*/, '')
        .replace(/^[-*•]+\s*/, '')
        .replace(/\*\*(.*?)\*\*/g, '$1')
        .replace(/`([^`]+)`/g, '$1')
        .replace(/\s+/g, ' ')
        .trim(),
    )
    .filter(Boolean)

  if (lines.length === 0) return null
  const chosen = lines.find(line => !isReleaseBoilerplateLine(line, latestVersion)) ?? lines[0]
  return chosen.length > 120 ? `${chosen.slice(0, 119)}…` : chosen
}
