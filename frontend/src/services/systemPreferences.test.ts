import { afterEach, describe, expect, it } from 'vitest'
import {
  SYS_NOTIF_KEY,
  SYS_UPDATE_AUTO_CHECK_KEY,
  SYS_UPDATE_INTERVAL_MIN_KEY,
  isAutoUpdateCheckEnabled,
  isBrowserNotificationsEnabled,
  readUpdateIntervalMinutes,
  scopedSystemPrefKey,
  writeSystemPref,
} from './systemPreferences'

afterEach(() => {
  localStorage.clear()
})

describe('systemPreferences account scoping', () => {
  it('isolates notification and update preferences across different user accounts', () => {
    const notifKey = writeSystemPref(SYS_NOTIF_KEY, 'false', 101)
    const checkKey = writeSystemPref(SYS_UPDATE_AUTO_CHECK_KEY, 'false', 101)
    const intervalKey = writeSystemPref(SYS_UPDATE_INTERVAL_MIN_KEY, '60', 101)

    expect(notifKey).toBe('sys_notif:101')
    expect(checkKey).toBe('sys_update_auto_check:101')
    expect(intervalKey).toBe('sys_update_interval_min:101')

    expect(isBrowserNotificationsEnabled(101)).toBe(false)
    expect(isAutoUpdateCheckEnabled(101)).toBe(false)
    expect(readUpdateIntervalMinutes(101)).toBe(60)

    // A second account on the same browser sees clean defaults, never account 101's toggles.
    expect(isBrowserNotificationsEnabled(202)).toBe(true)
    expect(isAutoUpdateCheckEnabled(202)).toBe(true)
    expect(readUpdateIntervalMinutes(202)).toBe(360)
  })

  it('clears legacy unscoped keys when an account saves scoped preferences', () => {
    localStorage.setItem(SYS_NOTIF_KEY, 'false')
    expect(isBrowserNotificationsEnabled(101)).toBe(false)

    writeSystemPref(SYS_NOTIF_KEY, 'false', 101)
    expect(localStorage.getItem(SYS_NOTIF_KEY)).toBeNull()
    expect(isBrowserNotificationsEnabled(101)).toBe(false)
    expect(isBrowserNotificationsEnabled(202)).toBe(true)
  })

  it('clamps interval minutes and formats unscoped key when userId is absent', () => {
    expect(scopedSystemPrefKey(SYS_NOTIF_KEY, null)).toBe('sys_notif')
    writeSystemPref(SYS_UPDATE_INTERVAL_MIN_KEY, '1', 7)
    expect(readUpdateIntervalMinutes(7)).toBe(5)
    writeSystemPref(SYS_UPDATE_INTERVAL_MIN_KEY, '9999', 7)
    expect(readUpdateIntervalMinutes(7)).toBe(1440)
  })
})
