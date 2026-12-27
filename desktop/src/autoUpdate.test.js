const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const test = require('node:test')

const {
  createAutoUpdateManager,
  defaultUpdateSettings,
  readUpdateSettings,
  reduceUpdateState,
  writeUpdateSettings,
  shouldAutoCheckForUpdates,
} = require('./autoUpdate')
const { EventEmitter } = require('node:events')
const { createQuitCoordinator } = require('./backendLifecycle')

function managerFixture(options = {}) {
  const updater = new EventEmitter()
  let installs = 0
  updater.quitAndInstall = () => { installs++ }
  updater.downloadUpdate = async () => { updater.emit('update-downloaded', { version: '3.0.0' }) }
  const manager = createAutoUpdateManager({ app: { getVersion: () => '2.0.0' }, updater, ...options })
  return { manager, updater, installs: () => installs }
}

test('automatic download and concurrent manual install use exactly one awaited stop/install', async () => {
  let stops = 0
  let release
  const f = managerFixture({ beforeInstall: () => {
    stops++
    return new Promise((resolve) => { release = resolve })
  } })
  const download = f.manager.downloadUpdate()
  const manual = f.manager.quitAndInstall()
  assert.equal(manual, f.manager.install())
  await Promise.resolve()
  assert.equal(stops, 1)
  assert.equal(f.installs(), 0)
  release({ ok: true })
  await Promise.all([download, manual])
  await f.manager.quitAndInstall()
  assert.equal(f.installs(), 1)
  assert.equal(stops, 1)
})

test('silent background download waits for explicit user install and does not auto-quit', async () => {
  const f = managerFixture({ beforeInstall: async () => ({ ok: true }) })
  assert.equal(f.updater.autoDownload, true)
  assert.equal(f.updater.autoInstallOnAppQuit, false)

  f.updater.emit('update-available', { version: '3.0.0', releaseNotes: '<h1>Maieutor v3.0.0</h1>' })
  f.updater.emit('download-progress', { percent: 55, bytesPerSecond: 1024 * 1024, transferred: 550, total: 1000 })
  assert.equal(f.manager.getState().phase, 'downloading')
  assert.equal(f.manager.getState().autoInstallPending, false)

  f.updater.emit('update-downloaded', { version: '3.0.0' })
  await Promise.resolve()
  assert.equal(f.manager.getState().phase, 'downloaded')
  assert.equal(f.manager.getState().message, '新版本已下载就绪，点击「更新并安装」即可开始安装')
  assert.equal(f.installs(), 0)

  // Clicking downloadUpdate when already downloaded immediately triggers install
  await f.manager.downloadUpdate()
  assert.equal(f.manager.getState().autoInstallPending, true)
  assert.equal(f.installs(), 1)
})

test('user clicking downloadUpdate during in-flight background download marks autoInstallPending and installs on completion', async () => {
  let downloadCalls = 0
  const updater = new EventEmitter()
  let installs = 0
  updater.quitAndInstall = () => { installs++ }
  updater.downloadUpdate = async () => {
    downloadCalls += 1
    throw new Error('should not start duplicate download while downloading')
  }
  const manager = createAutoUpdateManager({
    app: { getVersion: () => '2.5.1' },
    beforeInstall: async () => ({ ok: true }),
    updater,
  })

  updater.emit('update-available', { version: '2.5.2' })
  updater.emit('download-progress', { percent: 35, bytesPerSecond: 512000, transferred: 350, total: 1000 })
  assert.equal(manager.getState().phase, 'downloading')
  assert.equal(manager.getState().autoInstallPending, false)

  const pending = manager.downloadUpdate()
  assert.equal(manager.getState().autoInstallPending, true)
  assert.equal(downloadCalls, 0)
  assert.equal(installs, 0)

  updater.emit('update-downloaded', { version: '2.5.2' })
  await pending
  assert.equal(installs, 1)
  assert.equal(downloadCalls, 0)
})

test('error during download resets autoInstallPending to false', async () => {
  const updater = new EventEmitter()
  updater.quitAndInstall = () => {}
  updater.downloadUpdate = async () => {}
  const manager = createAutoUpdateManager({
    app: { getVersion: () => '2.5.1' },
    updater,
  })

  updater.emit('update-available', { version: '2.5.2' })
  updater.emit('download-progress', { percent: 20 })
  const pending = manager.downloadUpdate()
  assert.equal(manager.getState().autoInstallPending, true)

  updater.emit('error', new Error('network timeout'))
  await pending
  assert.equal(manager.getState().phase, 'error')
  assert.equal(manager.getState().autoInstallPending, false)
})

for (const failure of [false, { ok: false, timedOut: true }, new Error('stop failed')]) {
  test(`failed beforeInstall (${String(failure)}) aborts install with error state`, async () => {
    let prompts = 0
    const f = managerFixture({
      beforeInstall: async () => { if (failure instanceof Error) throw failure; return failure },
      onInstallError: () => prompts++,
    })
    assert.equal((await f.manager.quitAndInstall()).ok, false)
    assert.equal(f.installs(), 0)
    assert.equal(f.manager.getState().phase, 'error')
    assert.match(f.manager.getState().message, /已中止更新安装/)
    assert.equal(prompts, 0)
  })
}

test('installer exception after successful stop sets error and requests native recovery prompt once', async () => {
  const prompts = []
  const f = managerFixture({ beforeInstall: async () => ({ ok: true }), onInstallError: (error) => prompts.push(error) })
  let calls = 0
  f.updater.quitAndInstall = () => { calls++; throw new Error('installer failed') }
  const result = await f.manager.install()
  assert.equal(result.ok, false)
  assert.equal(f.manager.getState().phase, 'error')
  assert.equal(f.manager.getState().message, '更新未能启动，本地服务已停止，请退出后重新打开应用')
  assert.equal(prompts.length, 1)
  assert.equal(prompts[0].message, f.manager.getState().message)
  await f.manager.quitAndInstall()
  assert.equal(calls, 1)
  assert.equal(prompts.length, 1)
})

test('successful update cleanup passes updater-owned before-quit through without a second stop', async () => {
  let stops = 0
  let quits = 0
  const coordinator = createQuitCoordinator({
    stopBackend: async () => { stops++; return { ok: true } },
    app: { quit() { assert.fail('normal quit must not race updater') } },
  })
  const f = managerFixture({ beforeInstall: async () => {
    stops++
    coordinator.markCleanupComplete()
    return { ok: true }
  } })
  f.updater.quitAndInstall = () => {
    quits++
    coordinator.beforeQuit({ preventDefault() { assert.fail('updater quit intercepted') } })
  }
  assert.equal((await f.manager.install()).ok, true)
  assert.equal(stops, 1)
  assert.equal(quits, 1)
})

test('reduceUpdateState reports available update metadata', () => {
  const next = reduceUpdateState(
    { phase: 'idle', progressPercent: 0, message: '' },
    {
      type: 'update-available',
      payload: {
        version: '1.0.1',
        releaseDate: '2026-05-18T12:00:00Z',
        releaseNotes: 'Bug fixes',
      },
    },
  )

  assert.equal(next.phase, 'available')
  assert.equal(next.version, '1.0.1')
  assert.equal(next.releaseNotes, 'Bug fixes')
})

test('reduceUpdateState tracks download progress and downloaded state', () => {
  const downloading = reduceUpdateState(
    { phase: 'available', progressPercent: 0, message: '' },
    {
      type: 'download-progress',
      payload: { percent: 42.4, transferred: 420, total: 1000 },
    },
  )
  assert.equal(downloading.phase, 'downloading')
  assert.equal(downloading.progressPercent, 42)

  const downloaded = reduceUpdateState(downloading, {
    type: 'update-downloaded',
    payload: { version: '1.0.1' },
  })
  assert.equal(downloaded.phase, 'downloaded')
  assert.equal(downloaded.version, '1.0.1')
})

test('shouldAutoCheckForUpdates honors enabled flag and minimum interval', () => {
  const now = Date.now()
  assert.equal(shouldAutoCheckForUpdates(true, null, 30, now), true)
  assert.equal(shouldAutoCheckForUpdates(false, null, 30, now), false)
  assert.equal(shouldAutoCheckForUpdates(true, now - 5 * 60 * 1000, 30, now), false)
  assert.equal(shouldAutoCheckForUpdates(true, now - 31 * 60 * 1000, 30, now), true)
})

test('readUpdateSettings falls back to defaults and writeUpdateSettings persists values', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'mnemox-updater-'))
  const settingsPath = path.join(tmpDir, 'desktop-update-settings.json')

  assert.deepEqual(readUpdateSettings(settingsPath), defaultUpdateSettings())

  writeUpdateSettings(settingsPath, {
    autoCheck: false,
    intervalMinutes: 90,
    lastCheckedAt: 123,
  })

  assert.deepEqual(readUpdateSettings(settingsPath), {
    autoCheck: false,
    intervalMinutes: 90,
    lastCheckedAt: 123,
  })
})

test('concurrent checkForUpdates calls coalesce into a single updater check', async () => {
  let checkCalls = 0
  let releaseCheck
  const updater = new EventEmitter()
  updater.checkForUpdates = () => {
    checkCalls += 1
    return new Promise((resolve) => {
      releaseCheck = () => {
        updater.emit('update-available', { version: '2.5.1' })
        resolve()
      }
    })
  }
  updater.downloadUpdate = async () => {}
  updater.quitAndInstall = () => {}

  const manager = createAutoUpdateManager({ app: { getVersion: () => '2.5.0' }, updater })
  const first = manager.checkForUpdates()
  const second = manager.checkForUpdates()
  assert.equal(checkCalls, 1)
  releaseCheck()
  const [s1, s2] = await Promise.all([first, second])
  assert.equal(s1.phase, 'available')
  assert.equal(s2.version, '2.5.1')
})
