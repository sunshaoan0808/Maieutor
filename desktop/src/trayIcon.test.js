const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const test = require('node:test')

const {
  APP_ICON_PATH,
  TRAY_ICON_DATA_URL,
  createAppIcon,
  createTrayIcon,
} = require('./trayIcon')

test('tray icon is created from bundled Maieutor PNG image data', () => {
  const nativeImage = {
    createFromDataURL(dataUrl) {
      assert.equal(dataUrl, TRAY_ICON_DATA_URL)
      return {
        isEmpty() {
          return false
        },
      }
    },
  }

  assert.equal(createTrayIcon(nativeImage).isEmpty(), false)
})

test('tray icon creation fails clearly when Electron returns an empty image', () => {
  const nativeImage = {
    createFromDataURL() {
      return {
        isEmpty() {
          return true
        },
      }
    },
  }

  assert.throws(() => createTrayIcon(nativeImage), /Failed to create tray icon/)
})

test('packaged Maieutor app icon PNG and multi-size Windows ICO exist', () => {
  assert.equal(fs.existsSync(APP_ICON_PATH), true)
  const pngHeader = fs.readFileSync(APP_ICON_PATH).subarray(0, 8)
  assert.deepEqual(Array.from(pngHeader), [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])

  const icoPath = path.join(__dirname, '..', 'assets', 'icon.ico')
  assert.equal(fs.existsSync(icoPath), true)
  const icoBuf = fs.readFileSync(icoPath)
  assert.equal(icoBuf.readUInt16LE(0), 0)
  assert.equal(icoBuf.readUInt16LE(2), 1)
  const iconCount = icoBuf.readUInt16LE(4)
  assert.ok(iconCount >= 7, 'ICO should include 16..256px resolutions for Windows taskbar, shortcut, and installer')
  // Small sizes (< 256px) must use Windows 32-bit DIB/BMP (planes=1, header=0x28) so Shell/NSIS/resedit never fall back.
  for (let i = 0; i < iconCount; i += 1) {
    const entryOffset = 6 + i * 16
    const width = icoBuf.readUInt8(entryOffset) || 256
    const planes = icoBuf.readUInt16LE(entryOffset + 4)
    const bpp = icoBuf.readUInt16LE(entryOffset + 6)
    const dataOffset = icoBuf.readUInt32LE(entryOffset + 12)
    assert.equal(planes, 1, `ICO layer ${width}px must set planes=1`)
    assert.equal(bpp, 32, `ICO layer ${width}px must be 32-bit RGBA`)
    if (width < 256) {
      assert.equal(icoBuf.readUInt32LE(dataOffset), 40, `ICO layer ${width}px must use BITMAPINFOHEADER DIB`)
    }
  }

  const nativeImage = {
    createFromPath(filePath) {
      assert.equal(filePath, APP_ICON_PATH)
      return { isEmpty: () => false }
    },
    createFromDataURL() {
      assert.fail('should prefer high-res app icon PNG when available')
    },
  }
  assert.equal(createAppIcon(nativeImage).isEmpty(), false)
})
