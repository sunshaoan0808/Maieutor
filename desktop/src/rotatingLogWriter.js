const fs = require('node:fs/promises')
const path = require('node:path')
const { Writable } = require('node:stream')

const DEFAULT_MAX_BYTES = 5 * 1024 * 1024

// Writable's callbacks serialize every open/write/close/rename operation.
class RotatingLogWriter extends Writable {
  constructor({ logPath, maxBytes = DEFAULT_MAX_BYTES, backupPath, fileSystem = fs, onError = (...args) => console.error(...args) }) {
    super()
    if (!Number.isSafeInteger(maxBytes) || maxBytes < 1) throw new Error('Invalid log byte limit')
    this.logPath = logPath
    this.backupPath = backupPath || path.join(path.dirname(logPath), `${path.basename(logPath, '.log')}.1.log`)
    this.maxBytes = maxBytes
    this.fs = fileSystem
    this.onError = onError
    this.handle = null
    this.bytes = 0
    this.degraded = false
  }

  _construct(callback) {
    this.openFile().then(() => callback(), (error) => this.discard(error).then(() => callback()))
  }

  async rotate() {
    await this.closeFile()
    try { await this.fs.unlink(this.backupPath) } catch (error) {
      if (error.code !== 'ENOENT') throw error
    }
    await this.fs.rename(this.logPath, this.backupPath)
    this.handle = await this.fs.open(this.logPath, 'a')
    this.bytes = 0
  }

  async closeFile() {
    const handle = this.handle
    this.handle = null
    if (handle) await handle.close()
  }

  async openFile() {
    if (this.handle) return
    this.handle = await this.fs.open(this.logPath, 'a')
    this.bytes = (await this.handle.stat()).size
    // Preserve an oversized old log as the single backup; never read it into RAM.
    if (this.bytes > this.maxBytes) await this.rotate()
  }

  async discard(error) {
    if (!this.degraded) {
      this.degraded = true
      try { this.onError('[desktop] backend logging disabled; discarding output', error) } catch {}
    }
    try { await this.closeFile() } catch {}
  }

  _write(chunk, encoding, callback) {
    this.writeChunk(chunk, encoding).then(() => callback(), (error) => {
      // An emitted error would unpipe stdout/stderr and deadlock the child.
      this.discard(error).then(() => callback())
    })
  }

  async writeChunk(chunk, encoding) {
    if (this.degraded) return
    const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, encoding)
    const length = Buffer.byteLength(buffer)
    await this.openFile()
    let offset = 0
    while (offset < length) {
      if (this.bytes >= this.maxBytes) await this.rotate()
      const count = Math.min(length - offset, this.maxBytes - this.bytes)
      const { bytesWritten } = await this.handle.write(buffer, offset, count)
      if (!bytesWritten) throw new Error('Log write made no progress')
      offset += bytesWritten
      this.bytes += bytesWritten
    }
  }

  _final(callback) {
    this.closeFile().then(() => callback(), (error) => this.discard(error).then(() => callback()))
  }

  _destroy(error, callback) {
    this.closeFile().then(() => callback(error), (closeError) => callback(error || closeError))
  }
}

module.exports = { RotatingLogWriter, DEFAULT_MAX_BYTES }
