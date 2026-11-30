const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const { once } = require('node:events')
const { PassThrough } = require('node:stream')
const test = require('node:test')
const { RotatingLogWriter, DEFAULT_MAX_BYTES } = require('./rotatingLogWriter')
const { createBackendLifecycle } = require('./backendLifecycle')
const { EventEmitter } = require('node:events')

async function location(t) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'mnemox-logs-'))
  t.after(() => fs.rm(dir, { recursive: true, force: true }))
  return { dir, logPath: path.join(dir, 'backend.log'), backup: path.join(dir, 'backend.1.log') }
}
async function end(writer, chunk) {
  const done = once(writer, 'finish')
  writer.end(chunk)
  await done
}
function write(writer, chunk) {
  return new Promise((resolve, reject) => writer.write(chunk, (error) => error ? reject(error) : resolve()))
}

for (const first of ['stdout', 'stderr']) {
test(`shared writer stays open when ${first} end:false source ends first`, async (t) => {
  const loc = await location(t)
  const writer = new RotatingLogWriter(loc)
  const child = new EventEmitter()
  child.stdout = new PassThrough()
  child.stderr = new PassThrough()
  const lifecycle = createBackendLifecycle()
  lifecycle.track(child, writer)
  const second = first === 'stdout' ? 'stderr' : 'stdout'
  child[first].end(`${first}\n`)
  await once(child[first], 'end')
  assert.equal(writer.writableEnded, false)
  child[second].end(`${second}\n`)
  await once(child[second], 'end')
  assert.equal(writer.writableEnded, false)
  child.emit('exit', 0, null)
  assert.equal(writer.writableEnded, false)
  child.emit('close', 0, null)
  assert.equal((await lifecycle.stop()).ok, true)
  assert.equal(await fs.readFile(loc.logPath, 'utf8'), `${first}\n${second}\n\n[desktop] backend exited code=0 signal=null\n`)
})
}

test('default 5 MiB byte boundary rotates exactly, counting multibyte strings', async (t) => {
  const loc = await location(t)
  const writer = new RotatingLogWriter(loc)
  assert.equal(DEFAULT_MAX_BYTES, 5 * 1024 * 1024)
  await write(writer, Buffer.alloc(DEFAULT_MAX_BYTES - 3, 'a'))
  await write(writer, '中')
  assert.equal((await fs.stat(loc.logPath)).size, DEFAULT_MAX_BYTES)
  await assert.rejects(fs.stat(loc.backup), { code: 'ENOENT' })
  await end(writer, '尾')
  assert.equal((await fs.stat(loc.backup)).size, DEFAULT_MAX_BYTES)
  assert.equal((await fs.stat(loc.logPath)).size, Buffer.byteLength('尾'))
  assert.equal(await fs.readFile(loc.logPath, 'utf8'), '尾')
})

test('oversized chunk is split and only one full backup retained', async (t) => {
  const loc = await location(t)
  const writer = new RotatingLogWriter({ ...loc, maxBytes: 4 })
  await end(writer, Buffer.from('aaaabbbbccccdd'))
  assert.equal(await fs.readFile(loc.backup, 'utf8'), 'cccc')
  assert.equal(await fs.readFile(loc.logPath, 'utf8'), 'dd')
  assert.deepEqual((await fs.readdir(loc.dir)).sort(), ['backend.1.log', 'backend.log'])
})

test('startup oversized existing file is rotated without reading it', async (t) => {
  const loc = await location(t)
  await fs.writeFile(loc.logPath, 'oversized old file')
  await fs.writeFile(loc.backup, 'obsolete backup')
  const fileSystem = { ...fs, readFile() { assert.fail('must not read old logs') } }
  const writer = new RotatingLogWriter({ ...loc, maxBytes: 4, fileSystem })
  await write(writer, '')
  await end(writer)
  assert.equal(await fs.readFile(loc.backup, 'utf8'), 'oversized old file')
  assert.equal((await fs.stat(loc.logPath)).size, 0)
})

test('rotation closes fd before unlink/rename and opens new fd last (Windows locks)', async (t) => {
  const loc = await location(t)
  const operations = []
  let open = false
  const fileSystem = {
    ...fs,
    async open(...args) {
      operations.push('open')
      const handle = await fs.open(...args)
      open = true
      return {
        stat: () => handle.stat(),
        write: (...params) => handle.write(...params),
        async close() { operations.push('close'); await handle.close(); open = false },
      }
    },
    async unlink(...args) { assert.equal(open, false); operations.push('unlink'); return fs.unlink(...args) },
    async rename(...args) { assert.equal(open, false); operations.push('rename'); return fs.rename(...args) },
  }
  await end(new RotatingLogWriter({ ...loc, maxBytes: 4, fileSystem }), 'abcdef')
  assert.deepEqual(operations, ['open', 'close', 'unlink', 'rename', 'open', 'close'])
})

test('concurrent writes stay serialized through partial writes and rotation', async (t) => {
  const loc = await location(t)
  let active = 0
  const fileSystem = {
    ...fs,
    async open(...args) {
      const handle = await fs.open(...args)
      return {
        stat: () => handle.stat(),
        async write(buffer, offset, length) {
          active++
          assert.equal(active, 1)
          const result = await handle.write(buffer, offset, Math.min(length, 2))
          active--
          return result
        },
        close: () => handle.close(),
      }
    },
  }
  const writer = new RotatingLogWriter({ ...loc, maxBytes: 8, fileSystem })
  await Promise.all(['aaaa', 'bbbb', 'cccc', 'dddd'].map((chunk) => write(writer, chunk)))
  await end(writer)
  assert.equal(await fs.readFile(loc.backup, 'utf8'), 'aaaabbbb')
  assert.equal(await fs.readFile(loc.logPath, 'utf8'), 'ccccdddd')
})

for (const failure of ['open', 'write', 'rename']) {
  test(`${failure} disk error logs once, consumes subsequent bytes and does not block shutdown`, async (t) => {
    const loc = await location(t)
    let errors = 0
    const fail = () => { throw Object.assign(new Error('disk unavailable'), { code: failure === 'write' ? 'ENOSPC' : 'EACCES' }) }
    const fileSystem = {
      ...fs,
      async open(...args) {
        if (failure === 'open') fail()
        const handle = await fs.open(...args)
        return {
          stat: () => handle.stat(),
          write: failure === 'write' ? fail : (...params) => handle.write(...params),
          close: () => handle.close(),
        }
      },
      rename: failure === 'rename' ? fail : fs.rename,
    }
    const writer = new RotatingLogWriter({ ...loc, maxBytes: 4, fileSystem, onError() { errors++ } })
    const child = new EventEmitter()
    child.pid = 1
    child.stdout = new PassThrough()
    child.stderr = new PassThrough()
    child.kill = () => { child.stdout.end(); child.stderr.end(); child.emit('exit', 0); child.emit('close', 0) }
    const lifecycle = createBackendLifecycle()
    lifecycle.track(child, writer)
    await write(writer, 'trigger rotation')
    assert.equal(writer.degraded, true)
    child.stdout.write(Buffer.alloc(256 * 1024))
    child.stderr.write(Buffer.alloc(256 * 1024))
    assert.equal((await lifecycle.stop({ graceMs: 50, killMs: 50, flushMs: 1000 })).ok, true)
    assert.equal(errors, 1)
    assert.equal(writer.writableFinished, true)
  })
}
