import { describe, expect, it } from 'vitest'
import type { DesktopUpdateState } from './desktopUpdater'
import type { SystemUpdateInfo } from './systemApi'
import {
  formatReleaseSummary,
  getDisplayedLatestVersion,
  getDisplayedReleaseNotes,
  getUpdateOpenUrl,
  hasDownloadableUpdate,
  hasDirectDownloadUrl,
  isDesktopUpdateAvailable,
} from './updateDisplay'

const systemNoUpdate: SystemUpdateInfo = {
  has_update: false,
  current_version: '1.0.0',
  latest_version: '1.0.0',
  release_notes: '未配置更新源（APP_UPDATE_MANIFEST_URL）',
  checked_at: '2026-05-23T00:00:00Z',
}

describe('update display helpers', () => {
  it('shows no release link when a private manifest is unavailable (HTTP 404)', () => {
    const unavailable: SystemUpdateInfo = {
      has_update: false,
      current_version: '1.3.0',
      latest_version: null,
      checked_at: '2026-10-13T00:00:00Z',
    }
    expect(getDisplayedLatestVersion(unavailable)).toBeNull()
    expect(hasDownloadableUpdate(unavailable)).toBe(false)
    expect(getUpdateOpenUrl(unavailable)).toBeNull()
  })

  it('uses desktop updater availability even when the system manifest has no update', () => {
    const desktopState: DesktopUpdateState = {
      phase: 'available',
      version: '1.0.3',
      releaseNotes: 'Desktop release notes',
    }

    expect(isDesktopUpdateAvailable(desktopState)).toBe(true)
    expect(hasDownloadableUpdate(systemNoUpdate, desktopState)).toBe(true)
    expect(getDisplayedLatestVersion(systemNoUpdate, desktopState)).toBe('1.0.3')
    expect(getDisplayedReleaseNotes(systemNoUpdate, desktopState)).toBe('Desktop release notes')
  })

  it('falls back to the system manifest when desktop updater has no available update', () => {
    const systemInfo: SystemUpdateInfo = {
      has_update: true,
      current_version: '1.0.2',
      latest_version: '1.0.3',
      release_notes: 'Manifest release notes',
      checked_at: '2026-05-23T00:00:00Z',
    }

    expect(hasDownloadableUpdate(systemInfo, { phase: 'not-available', version: '1.0.2' })).toBe(true)
    expect(getDisplayedLatestVersion(systemInfo, { phase: 'not-available', version: '1.0.2' })).toBe('1.0.3')
    expect(getDisplayedReleaseNotes(systemInfo, { phase: 'not-available', releaseNotes: 'ignored' })).toBe('Manifest release notes')
  })

  it('opens release page when no installer asset URL is published', () => {
    const systemInfo: SystemUpdateInfo = {
      has_update: true,
      current_version: '1.0.6',
      latest_version: '1.0.7',
      release_notes: 'Release metadata only',
      release_page: 'https://github.com/wlohf/Maieutor/releases/tag/v1.0.7',
      checked_at: '2026-06-06T00:00:00Z',
    }

    expect(hasDirectDownloadUrl(systemInfo)).toBe(false)
    expect(getUpdateOpenUrl(systemInfo)).toBe('https://github.com/wlohf/Maieutor/releases/tag/v1.0.7')
  })

  it('prefers direct installer URL when present', () => {
    const systemInfo: SystemUpdateInfo = {
      has_update: true,
      current_version: '1.0.6',
      latest_version: '1.0.7',
      release_page: 'https://github.com/wlohf/Maieutor/releases/tag/v1.0.7',
      download_url: 'https://github.com/wlohf/Maieutor/releases/download/v1.0.7/Mnemox-Setup-1.0.7.exe',
      checked_at: '2026-06-06T00:00:00Z',
    }

    expect(hasDirectDownloadUrl(systemInfo)).toBe(true)
    expect(getUpdateOpenUrl(systemInfo)).toBe(systemInfo.download_url)
  })

  it('rejects non-https and javascript update URLs', () => {
    const unsafe: SystemUpdateInfo = {
      has_update: true,
      current_version: '1.0.6',
      latest_version: '1.0.7',
      download_url: 'javascript:alert(1)',
      release_page: 'http://insecure.example/release',
      checked_at: '2026-06-06T00:00:00Z',
    }
    expect(getUpdateOpenUrl(unsafe)).toBeNull()

    const fallbackSafe: SystemUpdateInfo = {
      ...unsafe,
      release_page: 'https://github.com/wlohf/Maieutor/releases/tag/v1.0.7',
    }
    expect(getUpdateOpenUrl(fallbackSafe)).toBe('https://github.com/wlohf/Maieutor/releases/tag/v1.0.7')
  })

  it('strips HTML tags, entities, and boilerplate headers from release notes', () => {
    const htmlNotes =
      '<h1>启问 Maieutor v2.5.2</h1><p>发布时间：2026-12-26</p><ul><li>修复了本地蒸馏卡死问题</li></ul>'
    expect(formatReleaseSummary(htmlNotes, '2.5.2')).toBe('修复了本地蒸馏卡死问题')
  })

  it('decodes HTML entities, strips markdown syntax, skips boilerplate, and truncates long lines', () => {
    const mdAndHtml =
      '<h2>Maieutor v2.5.3</h2><p>不替你学，教你会学。</p><p>本次重点修复</p><p>- **支持** `A &amp; B` &lt;测试&gt; &quot;引用&quot; &#39;单引号&#39;&nbsp;体验优化</p>'
    expect(formatReleaseSummary(mdAndHtml, '2.5.3')).toBe('支持 A & B <测试> "引用" \'单引号\' 体验优化')

    const onlyBoilerplate = '<h1>启问 Maieutor v2.5.2</h1><p>发布时间：2026-12-26</p>'
    expect(formatReleaseSummary(onlyBoilerplate, '2.5.2')).toBe('启问 Maieutor v2.5.2')

    const veryLong = `<p>${'更'.repeat(140)}</p>`
    const summary = formatReleaseSummary(veryLong, '2.5.2')
    expect(summary).toHaveLength(120)
    expect(summary?.endsWith('…')).toBe(true)
    expect(formatReleaseSummary(null)).toBeNull()
    expect(formatReleaseSummary('   ')).toBeNull()
  })
})
