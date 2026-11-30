function within(promise, ms) {
  let timer
  return Promise.race([
    promise.then(() => true),
    new Promise((resolve) => { timer = setTimeout(() => resolve(false), ms) }),
  ]).finally(() => clearTimeout(timer))
}

function createBackendLifecycle({ onError = (...args) => console.error(...args) } = {}) {
  let instance = null

  function track(child, logWriter) {
    if (instance) throw new Error('Backend lifecycle already has an instance')
    const state = { child, logWriter, exited: false, closed: false, spawnFailed: false, stopPromise: null }
    instance = state
    state.exitPromise = new Promise((resolve) => {
      child.once('exit', (code, signal) => {
        state.exited = true
        state.code = code
        state.signal = signal
        resolve()
      })
    })
    state.flushPromise = new Promise((resolve) => {
      if (!logWriter) return resolve()
      logWriter.once('finish', resolve)
      logWriter.once('error', (error) => { onError('[desktop] log flush failed', error); resolve() })
    })
    state.closePromise = new Promise((resolve) => {
      child.once('close', (code, signal) => {
        state.closed = true
        if (logWriter) logWriter.end(`\n[desktop] backend exited code=${code} signal=${signal}\n`)
        resolve()
      })
    })
    child.on('error', (error) => {
      // Spawn failure has no exit event, but Node still emits close.
      if (!child.pid) state.spawnFailed = true
      state.error = error
      onError('[desktop] backend process error', error)
    })
    if (logWriter) {
      child.stdout?.pipe(logWriter, { end: false })
      child.stderr?.pipe(logWriter, { end: false })
    }
    return state
  }

  function stop({ graceMs = 5000, killMs = 2000, flushMs = 2000 } = {}) {
    const state = instance
    if (!state) return Promise.resolve({ ok: true, alreadyStopped: true })
    if (state.stopPromise) return state.stopPromise
    state.stopPromise = Promise.resolve().then(async () => {
      const terminated = () => state.exited || state.closed || state.spawnFailed
      const signal = (name) => {
        try { state.child.kill(name) } catch (error) {
          state.error = error
          onError(`[desktop] backend ${name} failed`, error)
        }
      }
      if (!terminated()) {
        signal('SIGTERM')
        await within(Promise.race([state.exitPromise, state.closePromise]), graceMs)
      }
      if (!terminated()) {
        signal('SIGKILL')
        await within(Promise.race([state.exitPromise, state.closePromise]), killMs)
      }
      const drained = await within(state.closePromise.then(() => state.flushPromise), flushMs)
      if (!terminated() || !state.closed || !drained) {
        state.timedOut = true
        onError('[desktop] backend shutdown timed out', {
          pid: state.child.pid, exited: state.exited, closed: state.closed, drained,
        })
        return { ok: false, timedOut: true }
      }
      if (instance === state) instance = null
      return { ok: true }
    })
    return state.stopPromise
  }

  return { track, stop, getInstance: () => instance }
}

function createQuitCoordinator({ stopBackend, app, onBeforeQuit = () => {}, onError = (...args) => console.error(...args) }) {
  let cleanupComplete = false
  let quitPromise = null
  let isQuitting = false
  function beforeQuit(event) {
    if (cleanupComplete) return
    event.preventDefault()
    if (quitPromise) return quitPromise
    isQuitting = true
    quitPromise = Promise.resolve().then(async () => {
      try {
        const result = await stopBackend()
        if (result?.ok === false) onError('[desktop] quitting after backend shutdown timeout', result)
      } catch (error) {
        onError('[desktop] quitting after backend shutdown failure', error)
      } finally {
        cleanupComplete = true
        app.quit()
      }
    })
    // Set the shell's quitting state and clear reminders in the first event,
    // before yielding to the asynchronous backend shutdown.
    try { onBeforeQuit() } catch (error) { onError('[desktop] quit preparation failed', error) }
    return quitPromise
  }
  function markCleanupComplete() {
    cleanupComplete = true
    isQuitting = true
    onBeforeQuit()
  }
  return { beforeQuit, markCleanupComplete, get isQuitting() { return isQuitting } }
}

module.exports = { createBackendLifecycle, createQuitCoordinator }
