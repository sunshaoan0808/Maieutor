const assert = require('node:assert/strict')
const test = require('node:test')

const {
  applyApplicationMenuChrome,
  applyMainWindowChrome,
  buildMainWindowChromeOptions,
  buildTitleBarOverlay,
} = require('./windowChrome')

test('removes default Electron File/Edit/View/Window/Help menu bar on Windows and Linux', () => {
  for (const platform of ['win32', 'linux']) {
    const calls = []
    applyApplicationMenuChrome({
      platform,
      menu: { setApplicationMenu: (value) => calls.push(['appMenu', value]) },
    })
    applyMainWindowChrome({
      platform,
      win: {
        setMenuBarVisibility: (value) => calls.push(['visibility', value]),
        removeMenu: () => calls.push(['removeMenu']),
      },
    })
    assert.deepEqual(calls, [
      ['appMenu', null],
      ['visibility', false],
      ['removeMenu'],
    ])
  }
})

test('preserves native application menu bar on macOS so Cmd edit shortcuts stay active', () => {
  const calls = []
  applyApplicationMenuChrome({
    platform: 'darwin',
    menu: { setApplicationMenu: (value) => calls.push(['appMenu', value]) },
  })
  applyMainWindowChrome({
    platform: 'darwin',
    win: {
      setMenuBarVisibility: (value) => calls.push(['visibility', value]),
      removeMenu: () => calls.push(['removeMenu']),
    },
  })
  assert.deepEqual(calls, [])
})

test('builds light and dark Windows titleBarOverlay configs matching app palette', () => {
  assert.deepEqual(buildTitleBarOverlay({ theme: 'light' }), {
    color: '#F4F1EA',
    symbolColor: '#1E1C1A',
    height: 52,
  })
  assert.deepEqual(buildTitleBarOverlay({ theme: 'dark' }), {
    color: '#141311',
    symbolColor: '#ECE8DF',
    height: 52,
  })
  assert.deepEqual(buildTitleBarOverlay(), {
    color: '#F4F1EA',
    symbolColor: '#1E1C1A',
    height: 52,
  })
})

test('enables hidden titleBarStyle + titleBarOverlay only on win32', () => {
  assert.deepEqual(buildMainWindowChromeOptions({ platform: 'win32', theme: 'light' }), {
    titleBarStyle: 'hidden',
    titleBarOverlay: {
      color: '#F4F1EA',
      symbolColor: '#1E1C1A',
      height: 52,
    },
  })
  assert.deepEqual(buildMainWindowChromeOptions({ platform: 'win32', theme: 'dark' }), {
    titleBarStyle: 'hidden',
    titleBarOverlay: {
      color: '#141311',
      symbolColor: '#ECE8DF',
      height: 52,
    },
  })
  assert.deepEqual(buildMainWindowChromeOptions({ platform: 'darwin', theme: 'dark' }), {})
  assert.deepEqual(buildMainWindowChromeOptions({ platform: 'linux', theme: 'light' }), {})
})
