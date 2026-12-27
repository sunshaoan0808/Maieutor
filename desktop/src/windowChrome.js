function buildTitleBarOverlay({ theme = 'light' } = {}) {
  if (theme === 'dark') {
    return {
      color: '#141311',
      symbolColor: '#ECE8DF',
      height: 52,
    }
  }
  return {
    color: '#F4F1EA',
    symbolColor: '#1E1C1A',
    height: 52,
  }
}

function buildMainWindowChromeOptions({ platform = process.platform, theme = 'light' } = {}) {
  if (platform === 'win32') {
    return {
      titleBarStyle: 'hidden',
      titleBarOverlay: buildTitleBarOverlay({ theme }),
    }
  }
  return {}
}

function applyApplicationMenuChrome({ menu, platform = process.platform }) {
  if (platform !== 'darwin' && typeof menu?.setApplicationMenu === 'function') {
    menu.setApplicationMenu(null)
  }
}

function applyMainWindowChrome({ win, platform = process.platform }) {
  if (platform !== 'darwin') {
    if (typeof win?.setMenuBarVisibility === 'function') {
      win.setMenuBarVisibility(false)
    }
    if (typeof win?.removeMenu === 'function') {
      win.removeMenu()
    }
  }
}

module.exports = {
  applyApplicationMenuChrome,
  applyMainWindowChrome,
  buildMainWindowChromeOptions,
  buildTitleBarOverlay,
}
