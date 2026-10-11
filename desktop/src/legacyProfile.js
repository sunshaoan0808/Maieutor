const fs = require('node:fs')
const path = require('node:path')

/**
 * Electron's new product name changes the default userData directory.
 * Keep existing Maieutor users' previously saved settings, local DB and login
 * tokens in their historical location instead of silently creating a new DB.
 */
function existingLegacyProfileDir(appDataPath, exists = fs.existsSync) {
  const candidate = path.join(appDataPath, 'Mnemox')
  return exists(candidate) ? candidate : null
}

module.exports = { existingLegacyProfileDir }
