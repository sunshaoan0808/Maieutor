import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Download, ExternalLink, RefreshCw, RotateCw } from 'lucide-react'
import { Badge, Button, Input, KeyValue, Notice, SwitchField, toast } from '../../../ui'
import { checkSystemUpdate, getSystemVersion, type SystemUpdateInfo } from '../../../services/systemApi'
import {
  checkForDesktopUpdate,
  downloadDesktopUpdate,
  getDesktopUpdateState,
  isDesktopUpdaterAvailable,
  quitAndInstallDesktopUpdate,
  setDesktopUpdateSettings,
  subscribeDesktopUpdateState,
  type DesktopUpdateState,
} from '../../../services/desktopUpdater'
import {
  formatReleaseSummary,
  getDisplayedLatestVersion,
  getDisplayedReleaseNotes,
  getUpdateOpenUrl,
  hasDownloadableUpdate,
} from '../../../services/updateDisplay'
import { getApiErrorMessage } from '../../../services/apiClient'
import { formatStamp } from '../../../lib/dates'
import { useSourceCodeUrl } from '../../../app/useSourceCodeUrl'
import { tr } from '../../../i18n'
import { useAuthStore } from '../../../stores/authStore'
import {
  SYS_NOTIF_KEY,
  SYS_UPDATE_AUTO_CHECK_KEY,
  SYS_UPDATE_INTERVAL_MIN_KEY,
  isAutoUpdateCheckEnabled,
  isBrowserNotificationsEnabled,
  readUpdateIntervalMinutes,
  writeSystemPref,
} from '../../../services/systemPreferences'
import { Group, Row, Rows, settingsStyles as s } from '../SettingsDialog'

const LAST_KEY = 'sys_update_last'

function formatTransferSpeed(bytesPerSecond?: number): string {
  if (!bytesPerSecond || bytesPerSecond <= 0) return ''
  if (bytesPerSecond >= 1024 * 1024) {
    return `${(bytesPerSecond / (1024 * 1024)).toFixed(1)} MB/s`
  }
  return `${Math.max(1, Math.round(bytesPerSecond / 1024))} KB/s`
}

function readLast(): SystemUpdateInfo | null {
  try {
    const raw = localStorage.getItem(LAST_KEY)
    return raw ? (JSON.parse(raw) as SystemUpdateInfo) : null
  } catch {
    return null
  }
}

export function SystemSection() {
  const userId = useAuthStore(st => st.user?.id ?? null)
  const sourceCodeUrl = useSourceCodeUrl()
  const version = useQuery({ queryKey: ['system', 'version'], queryFn: getSystemVersion, staleTime: Infinity })
  const desktop = isDesktopUpdaterAvailable()
  const [info, setInfo] = useState<SystemUpdateInfo | null>(readLast)
  const [desk, setDesk] = useState<DesktopUpdateState | null>(null)
  const [checking, setChecking] = useState(false)
  const [autoCheck, setAutoCheck] = useState(() => isAutoUpdateCheckEnabled(userId))
  const [interval, setIntervalMin] = useState(() => String(readUpdateIntervalMinutes(userId)))
  const [notif, setNotif] = useState(() => isBrowserNotificationsEnabled(userId))

  useEffect(() => {
    setAutoCheck(isAutoUpdateCheckEnabled(userId))
    setIntervalMin(String(readUpdateIntervalMinutes(userId)))
    setNotif(isBrowserNotificationsEnabled(userId))
  }, [userId])

  useEffect(() => {
    if (!desktop) return
    void getDesktopUpdateState().then(setDesk).catch(() => undefined)
    const off = subscribeDesktopUpdateState(setDesk)
    return () => off?.()
  }, [desktop])

  const check = async () => {
    setChecking(true)
    try {
      const [sys, d] = await Promise.all([
        checkSystemUpdate({ quiet: true }),
        desktop ? checkForDesktopUpdate().catch(() => null) : Promise.resolve(null),
      ])
      setInfo(sys)
      if (d) setDesk(d)
      localStorage.setItem(LAST_KEY, JSON.stringify(sys))
      if (sys.latest_version && !hasDownloadableUpdate(sys, d)) toast.success('已经是最新版本')
    } catch (e) {
      toast.error(getApiErrorMessage(e, '检查更新失败'))
    } finally {
      setChecking(false)
    }
  }

  const saveUpdatePrefs = async () => {
    const minutes = String(Math.max(5, Math.min(1440, Number(interval) || 360)))
    const autoCheckKey = writeSystemPref(SYS_UPDATE_AUTO_CHECK_KEY, String(autoCheck), userId)
    writeSystemPref(SYS_UPDATE_INTERVAL_MIN_KEY, minutes, userId)
    writeSystemPref(SYS_NOTIF_KEY, String(notif), userId)
    window.dispatchEvent(new StorageEvent('storage', { key: autoCheckKey, newValue: String(autoCheck) }))
    if (desktop) await setDesktopUpdateSettings({ autoCheck, intervalMinutes: Number(minutes) }).catch(() => undefined)
    if (notif && 'Notification' in window && Notification.permission === 'default') void Notification.requestPermission()
    toast.success('已保存')
  }

  const latest = getDisplayedLatestVersion(info, desk)
  const notes = getDisplayedReleaseNotes(info, desk)
  const releaseSummary = formatReleaseSummary(notes, latest)
  const isDownloading = desk?.phase === 'downloading'
  const isDownloaded = desk?.phase === 'downloaded'
  const progressPercent = Math.max(0, Math.min(100, Math.round(desk?.progressPercent ?? 0)))
  const speedText = formatTransferSpeed(desk?.bytesPerSecond)
  const canDownload = hasDownloadableUpdate(info, desk) || isDownloading || isDownloaded
  const openUrl = getUpdateOpenUrl(info)

  return (
    <>
      <Group title="版本">
        <Rows>
          <Row label={<>{tr('启问')} v{version.data?.current_version ?? '…'}</>} hint="不替你学，教你会学。">
            <Button size="sm" icon={<RefreshCw />} loading={checking} onClick={() => void check()}>
              检查更新
            </Button>
          </Row>
          {sourceCodeUrl && (
            <Row label="源代码" hint="以 MIT 许可证开源。">
              <Button size="sm" icon={<ExternalLink />} onClick={() => window.open(sourceCodeUrl, '_blank', 'noopener,noreferrer')}>
                查看
              </Button>
            </Row>
          )}
        </Rows>
        {canDownload && (
          <Notice tone="ink" title={isDownloaded ? `新版本 v${latest} 已就绪` : `有新版本 v${latest}`} className={s.testResult} role="status" actions={
            isDownloaded ? (
              <Button
                size="sm"
                variant="primary"
                icon={<RotateCw />}
                onClick={() => void quitAndInstallDesktopUpdate().catch(e => toast.error(getApiErrorMessage(e, '启动安装失败')))}
              >
                更新并安装
              </Button>
            ) : desktop && isDownloading ? (
              desk?.autoInstallPending ? (
                <Button size="sm" variant="primary" loading disabled>
                  下载中 {progressPercent}%（完成后自动安装）
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="primary"
                  icon={<Download />}
                  onClick={() => void downloadDesktopUpdate().then(setDesk).catch(e => toast.error(getApiErrorMessage(e, '下载失败')))}
                >
                  更新并安装
                </Button>
              )
            ) : desktop ? (
              <Button
                size="sm"
                variant="primary"
                icon={<Download />}
                onClick={() => void downloadDesktopUpdate().then(setDesk).catch(e => toast.error(getApiErrorMessage(e, '下载失败')))}
              >
                更新并安装
              </Button>
            ) : openUrl ? (
              <Button size="sm" variant="primary" icon={<Download />} onClick={() => window.open(openUrl, '_blank', 'noopener,noreferrer')}>
                {info?.download_url ? '下载更新' : '查看更新'}
              </Button>
            ) : undefined
          }>
            <div>{releaseSummary || (isDownloaded ? '已在后台下载完成，点击「更新并安装」即可开始安装。' : '更新说明未提供。')}</div>
            {desktop && isDownloading && (
              <div style={{ marginTop: 10 }}>
                <div
                  role="progressbar"
                  aria-label="更新下载进度"
                  aria-valuenow={progressPercent}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  style={{
                    position: 'relative',
                    width: '100%',
                    height: 5,
                    overflow: 'hidden',
                    borderRadius: 999,
                    background: 'var(--mx-surface-2)',
                    boxShadow: 'inset 0 0.5px 1px rgba(0, 0, 0, 0.08)',
                  }}
                >
                  <div
                    style={{
                      width: `${progressPercent}%`,
                      height: '100%',
                      borderRadius: 'inherit',
                      background: 'var(--mx-ink)',
                      transition: 'width 220ms cubic-bezier(0.22, 1, 0.36, 1)',
                    }}
                  />
                </div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginTop: 6,
                    fontSize: '0.75rem',
                    color: 'var(--mx-text-3)',
                    fontVariantNumeric: 'tabular-nums',
                  }}
                >
                  <span>下载进度 {progressPercent}%</span>
                  <span>{speedText || '连接更新源…'}</span>
                </div>
              </div>
            )}
          </Notice>
        )}
        {info && (
          <div style={{ marginTop: 12 }}>
            <KeyValue
              items={[
                ['上次检查', formatStamp(info.checked_at)],
                ['最新版本', latest ? <Badge tone={canDownload ? 'ink' : 'success'}>v{latest}</Badge> : '未配置更新源'],
                ...(desk ? ([['桌面更新', desk.message || desk.phase]] as Array<[string, string]>) : []),
              ]}
            />
          </div>
        )}
      </Group>

      <Group title="隐私与数据">
        <Rows>
          <Row label="隐私说明" hint="了解账号、学习数据及外部 AI 供应商的数据处理。"><a href="/privacy" target="_blank" rel="noopener noreferrer">查看隐私说明</a></Row>
        </Rows>
      </Group>
      <Group title="自动检查与通知">
        <Rows>
          <div className={s.row}>
            <div style={{ flex: 1 }} className={s.stack}>
              <SwitchField label="自动检查更新" checked={autoCheck} onCheckedChange={setAutoCheck} />
              <SwitchField label="发现新版本时发送系统通知" description="需要浏览器或系统授予通知权限。" checked={notif} onCheckedChange={setNotif} />
            </div>
          </div>
          <Row label="检查间隔" htmlFor="sys-int" hint="5 分钟到 24 小时">
            <div style={{ width: 150 }}>
              <Input id="sys-int" type="number" min={5} max={1440} value={interval} disabled={!autoCheck} onChange={e => setIntervalMin(e.target.value)} suffix="分钟" />
            </div>
          </Row>
        </Rows>
        <div className={s.actions} style={{ marginTop: 12 }}>
          <Button variant="primary" size="sm" onClick={() => void saveUpdatePrefs()}>
            保存
          </Button>
        </div>
      </Group>
    </>
  )
}
