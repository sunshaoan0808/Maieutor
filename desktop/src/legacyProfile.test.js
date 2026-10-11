const test = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { existingLegacyProfileDir } = require('./legacyProfile')

test('an existing desktop profile keeps its old persisted path after rebranding', () => {
  const appData = path.join('C:', 'Users', 'example', 'AppData', 'Roaming')
  const legacy = path.join(appData, 'Mnemox')
  assert.equal(existingLegacyProfileDir(appData, p => p === legacy), legacy)
})

test('new desktop installations use Electron\'s new Maieutor userData directory', () => {
  assert.equal(existingLegacyProfileDir('/tmp/appdata', () => false), null)
})
