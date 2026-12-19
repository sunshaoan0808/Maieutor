/**
 * Storage boundary for browser-persisted preferences:
 *
 * Account-scoped keys (partitioned by `userId` so switching accounts on a
 * shared browser never leaks notification/update preferences):
 *   - `sys_notif`
 *   - `sys_update_auto_check`
 *   - `sys_update_interval_min`
 *   - `sys_update_notified_version`
 *
 * Device-level ergonomic keys (intentionally kept per-browser, not per-account):
 *   - `mx_chat_column_width_px`
 *   - `mx_chat_reader_width_pct`
 *   - `maieutor:reader-outline-open`
 *   - `sys_update_last`
 */

export const SYS_NOTIF_KEY = 'sys_notif'
export const SYS_UPDATE_AUTO_CHECK_KEY = 'sys_update_auto_check'
export const SYS_UPDATE_INTERVAL_MIN_KEY = 'sys_update_interval_min'
export const SYS_UPDATE_NOTIFIED_VERSION_KEY = 'sys_update_notified_version'

export type AccountScopedSystemPrefKey =
  | typeof SYS_NOTIF_KEY
  | typeof SYS_UPDATE_AUTO_CHECK_KEY
  | typeof SYS_UPDATE_INTERVAL_MIN_KEY
  | typeof SYS_UPDATE_NOTIFIED_VERSION_KEY

function normalizeUserId(userId: number | null | undefined): number | null {
  return typeof userId === 'number' && Number.isSafeInteger(userId) && userId > 0 ? userId : null
}

export function scopedSystemPrefKey(
  baseKey: AccountScopedSystemPrefKey,
  userId: number | null | undefined,
): string {
  const uid = normalizeUserId(userId)
  return uid === null ? baseKey : `${baseKey}:${uid}`
}

export function readSystemPref(
  baseKey: AccountScopedSystemPrefKey,
  userId: number | null | undefined,
): string | null {
  try {
    const uid = normalizeUserId(userId)
    if (uid !== null) {
      const scoped = localStorage.getItem(`${baseKey}:${uid}`)
      if (scoped !== null) return scoped
    }
    return localStorage.getItem(baseKey)
  } catch {
    return null
  }
}

export function writeSystemPref(
  baseKey: AccountScopedSystemPrefKey,
  value: string,
  userId: number | null | undefined,
): string {
  const key = scopedSystemPrefKey(baseKey, userId)
  try {
    localStorage.setItem(key, value)
    if (key !== baseKey) {
      // Remove any legacy unscoped value once an account saves its scoped setting
      // so other accounts on the same browser start from clean defaults.
      localStorage.removeItem(baseKey)
    }
  } catch {
    /* storage may be unavailable */
  }
  return key
}

export function isBrowserNotificationsEnabled(userId: number | null | undefined): boolean {
  return readSystemPref(SYS_NOTIF_KEY, userId) !== 'false'
}

export function isAutoUpdateCheckEnabled(userId: number | null | undefined): boolean {
  return readSystemPref(SYS_UPDATE_AUTO_CHECK_KEY, userId) !== 'false'
}

export function readUpdateIntervalMinutes(userId: number | null | undefined): number {
  const raw = readSystemPref(SYS_UPDATE_INTERVAL_MIN_KEY, userId) ?? '360'
  const parsed = Number.parseInt(raw, 10)
  return Number.isNaN(parsed) ? 360 : Math.min(Math.max(parsed, 5), 1440)
}
