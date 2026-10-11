#!/usr/bin/env node
// Keep this manifest outside the web root: it contains source file identities.
import { createHash } from 'node:crypto'
import { lstat, readFile, readdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const sourceDirectories = ['src', 'public', 'scripts']
const fixedSources = new Set(['index.html', 'nginx.conf', 'Dockerfile', '.dockerignore'])
const sourcePattern = /^(?:package.*\.json|tsconfig.*\.json|vite\.config\.ts)$/

async function digestFile(filename) {
  const stat = await lstat(filename)
  if (!stat.isFile() || stat.isSymbolicLink()) throw new Error('Manifest inputs must be regular files')
  return createHash('sha256').update(await readFile(filename)).digest('hex')
}

async function treeHashes(directory, prefix = '') {
  const hashes = {}
  for (const item of (await readdir(directory, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name))) {
    const name = prefix ? `${prefix}/${item.name}` : item.name
    if (/[\\\r\n\0]/.test(name)) throw new Error('Unsupported manifest path')
    if (item.isSymbolicLink()) throw new Error('Manifest inputs must not contain symlinks')
    if (item.isDirectory()) Object.assign(hashes, await treeHashes(path.join(directory, item.name), name))
    else hashes[name] = await digestFile(path.join(directory, item.name))
  }
  return hashes
}

export async function writeManifest({ root, output, revision, dist = path.join(root, 'dist') }) {
  if (!/^(?:[0-9a-f]{40}|unknown)$/.test(revision)) throw new Error('Invalid build revision')
  const relativeOutput = path.relative(path.resolve(dist), path.resolve(output))
  if (!relativeOutput || (!relativeOutput.startsWith(`..${path.sep}`) && relativeOutput !== '..' && !path.isAbsolute(relativeOutput))) {
    throw new Error('Build manifest must not be written inside the public dist directory')
  }
  const sources = {}
  for (const directory of sourceDirectories) {
    try {
      const stat = await lstat(path.join(root, directory))
      if (stat.isSymbolicLink() || !stat.isDirectory()) throw new Error('Invalid source directory')
      Object.assign(sources, await treeHashes(path.join(root, directory), directory))
    } catch (error) {
      if (error.code !== 'ENOENT' || directory !== 'public') throw error
    }
  }
  for (const name of (await readdir(root)).sort()) {
    if (fixedSources.has(name) || sourcePattern.test(name)) {
      sources[name] = await digestFile(path.join(root, name))
    }
  }
  for (const required of ['index.html', 'package.json', 'package-lock.json', 'Dockerfile', 'nginx.conf', '.dockerignore', 'tsconfig.json', 'vite.config.ts']) {
    if (!(required in sources)) throw new Error('Required build source missing')
  }
  const distStat = await lstat(dist)
  if (!distStat.isDirectory() || distStat.isSymbolicLink()) throw new Error('Invalid dist directory')
  const assets = await treeHashes(dist)
  if (!assets['index.html']) throw new Error('Built index.html missing')
  const manifest = { schema_version: 1, revision, sources, assets }
  await writeFile(output, JSON.stringify(manifest) + '\n', { mode: 0o600 })
  return manifest
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2)
  if (args.length !== 2 || args[0] !== '--output') throw new Error('Usage: write-build-manifest.mjs --output PRIVATE_PATH')
  await writeManifest({
    root: path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..'),
    output: path.resolve(args[1]),
    revision: process.env.MNEMOX_REVISION || 'unknown',
  })
}
