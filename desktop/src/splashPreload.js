const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('maieutorSplash', {
  getBootContext: () => ipcRenderer.invoke('desktop-splash:get-context'),
  notifyEntered: () => ipcRenderer.invoke('desktop-splash:complete'),
  onBootReady: (callback) => {
    const handler = () => callback()
    ipcRenderer.on('desktop-splash:ready', handler)
    return () => ipcRenderer.removeListener('desktop-splash:ready', handler)
  },
  onBootError: (callback) => {
    const handler = (_event, payload) => callback(payload)
    ipcRenderer.on('desktop-splash:error', handler)
    return () => ipcRenderer.removeListener('desktop-splash:error', handler)
  },
})
