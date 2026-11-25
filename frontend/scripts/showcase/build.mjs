// Builds the concept-progress design preview into a static folder.
// Usage: node scripts/showcase/build.mjs /absolute/out/dir
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const frontend = resolve(here, '../..')
const outDir = resolve(process.argv[2] || join(frontend, '..', 'output', 'concept-progress-showcase'))
const { build } = await import('vite')
await build({
  configFile: join(frontend, 'vite.config.ts'), root: frontend, logLevel: 'warn', base: './',
  build: { outDir, emptyOutDir: true, target: 'esnext', rollupOptions: { input: join(here, 'concept-progress.html') } },
})
console.log('built', join(outDir, 'scripts/showcase/concept-progress.html'))
