/**
 * Stage 3 legacy CSS removal guard. Run from any directory:
 *   node frontend/scripts/legacy-css-contract.mjs
 * This is a conservative static contract, NOT a browser/visual acceptance test.
 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import postcss from 'postcss'
import ts from 'typescript'

const frontend = fileURLToPath(new URL('../', import.meta.url))
const src = path.join(frontend, 'src')
const walk = dir => fs.readdirSync(dir, { withFileTypes: true }).flatMap(entry =>
  entry.isDirectory() ? walk(path.join(dir, entry.name)) : [path.join(dir, entry.name)])
const relative = file => path.relative(frontend, file).replace(/\\/g, '/')
const files = walk(src).filter(file => /\.(css|tsx?|html)$/.test(file) && !/\.(test|spec)\./.test(file))
// Exact custom-property declarations in the removed index.css, not a blanket
// ban on non-mx properties (Radix and component-local properties remain valid).
const legacyVariables = new Set(`
--bg-base --bg-surface --bg-elevated --bg-overlay --bg-input --bg-primary --bg-secondary --bg-tertiary --bg-sidebar --bg-chat
--brand-400 --brand-500 --brand-600 --primary-50 --primary-100 --primary-200 --primary-300 --primary-400 --primary-500 --primary-600 --primary-700
--accent-50 --accent-100 --accent-200 --accent-400 --accent-500 --accent-600 --accent-700 --teal-400 --amber-400 --rose-400
--success --warning --error --info --text-primary --text-secondary --text-tertiary --text-muted --text-inverse
--border-color --border-light --divider --border-subtle --border-strong
--shadow-xs --shadow-sm --shadow-md --shadow-lg --shadow-xl --shadow-inner --shadow-ring
--surface-stage --surface-action --surface-info --surface-chip --gray-50 --gray-100 --gray-200 --gray-300 --gray-400 --gray-800 --gray-900
--space-1 --space-2 --space-3 --space-4 --space-5 --space-6 --space-8 --space-10 --space-12
--radius-sm --radius-md --radius-lg --radius-xl --radius-2xl --radius-full
--ease-out --ease-in-out --ease-spring --duration-fast --duration-normal --duration-slow
`.trim().split(/\s+/))
const oldAnimations = new Set('fadeIn fadeInUp scaleIn slideInRight pulse blink shimmer breathe navLogoSheen railActiveIn timerBreath panelReveal'.split(' '))
const errors = []
const animationEvidence = []
const dynamicEvidence = []
const graph = new Map()
const fail = message => errors.push(message)

assert.equal(fs.existsSync(path.join(src, 'index.css')), false, 'Do not restore legacy global CSS')
const manifest = JSON.parse(fs.readFileSync(path.join(frontend, 'package.json'), 'utf8'))
assert.equal(Object.keys({ ...manifest.dependencies, ...manifest.devDependencies }).some(name => /^(antd|@ant-design\/)/.test(name)), false)

for (const file of files) {
  const text = fs.readFileSync(file, 'utf8')
  // Includes strings in inline styles, nested fallback values and JS property
  // reads/writes, rather than only CSS var() calls.
  for (const match of text.matchAll(/--[\w-]+/g)) {
    if (legacyVariables.has(match[0])) fail(`${relative(file)} consumes/restores ${match[0]}`)
  }
  if (file.endsWith('.css')) {
    const ast = postcss.parse(text, { from: file })
    ast.walkRules(rule => {
      if (/\.(?:mnemox-|ant-|compact-calendar\b|panel-splitter\b|fade-in\b|scale-in\b|slide-in-right\b)/.test(rule.selector)) {
        fail(`${relative(file)} restores an archived selector: ${rule.selector}`)
      }
    })
    const localAnimations = new Set()
    ast.walkAtRules(/keyframes$/, rule => localAnimations.add(rule.params))
    ast.walkDecls(/^animation(?:-name)?$/, decl => {
      for (const name of decl.value.match(/[A-Za-z_][\w-]*/g) || []) {
        if (!oldAnimations.has(name)) continue
        // CSS modules rename both their definition and use. No dependency on
        // the removed global animation exists when a local definition exists.
        if (!localAnimations.has(name)) fail(`${relative(file)} needs global animation ${name}`)
        else animationEvidence.push(`${relative(file)}: ${name} defined locally`)
      }
    })
    continue
  }
  if (!/\.tsx?$/.test(file)) continue
  const ast = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true)
  const imports = []
  const visit = node => {
    if (ts.isStringLiteralLike(node) || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) {
      const value = node.text
      if (/(?:^|\/)index\.css$/.test(value)) fail(`${relative(file)} imports legacy CSS`)
      if (/^(?:antd|@ant-design\/)/.test(value)) fail(`${relative(file)} imports Ant`)
      // Template fragments are checked too: constructing an old classname
      // dynamically is not equivalent to "zero exact full-string references".
      if (/(?:^|[^a-zA-Z0-9_-])(?:mnemox-|ant-|compact-calendar|panel-splitter|fade-in|scale-in|slide-in-right)/.test(value)) {
        let attribute = node.parent
        while (attribute && !ts.isJsxAttribute(attribute) && !ts.isJsxElement(attribute) && !ts.isJsxSelfClosingElement(attribute)) attribute = attribute.parent
        const isComposerId = value === 'mnemox-chat-input' && relative(file) === 'src/features/coach/Composer.tsx' && attribute && ts.isJsxAttribute(attribute) && attribute.name.getText(ast) === 'id'
        const isTaskMarker = relative(file) === 'src/lib/editorTaskMarkers.ts' && value.includes('mnemox-task:')
        const isServiceEvent = value === 'mnemox-ai-providers-updated' && relative(file) === 'src/services/aiSettingsApi.ts'
        const isChatModelEvent = relative(file) === 'src/features/coach/chatModelOptions.ts'
          && ['mnemox-chat-model-changed', 'mnemox-chat-reasoning-effort-changed'].includes(value)
          && ts.isVariableDeclaration(node.parent)
          && ['CHAT_MODEL_CHANGE_EVENT', 'CHAT_REASONING_EFFORT_CHANGE_EVENT'].includes(node.parent.name.getText(ast))
        const isSvgAttribute = value === 'dominant-baseline' && relative(file) === 'src/ui/RichVisualBlock.tsx'
        if (!(isComposerId || isTaskMarker || isServiceEvent || isChatModelEvent || isSvgAttribute)) fail(`${relative(file)}: review legacy-looking string ${JSON.stringify(value)}`)
        else dynamicEvidence.push(`${relative(file)}: ${isComposerId ? 'ID, not CSS class' : 'non-class string'}`)
      }
      if ((ts.isImportDeclaration(node.parent) || ts.isExportDeclaration(node.parent)) && value.startsWith('.')) imports.push(value)
      if (ts.isCallExpression(node.parent) && node.parent.expression.kind === ts.SyntaxKind.ImportKeyword && value.startsWith('.')) imports.push(value)
    }
    ts.forEachChild(node, visit)
  }
  visit(ast)
  graph.set(file, imports)
}
const reached = new Set()
function traverse(file) {
  if (reached.has(file)) return
  reached.add(file)
  for (const specifier of graph.get(file) || []) {
    const stem = path.resolve(path.dirname(file), specifier)
    const dependency = [stem, `${stem}.tsx`, `${stem}.ts`, `${stem}/index.tsx`, `${stem}/index.ts`].find(candidate => fs.existsSync(candidate) && fs.statSync(candidate).isFile())
    if (dependency) traverse(dependency)
  }
}
traverse(path.join(src, 'main.tsx'))
const app = fs.readFileSync(path.join(src, 'App.tsx'), 'utf8')
const routes = [...app.matchAll(/<Route\s+path="([^"]+)"/g)].map(match => match[1])
assert.ok(reached.has(path.join(src, 'ui/MarkdownLiveEditor.tsx')), 'Audit must include the real editor')
const editor = fs.readFileSync(path.join(src, 'ui/MarkdownLiveEditor.tsx'), 'utf8')
assert.ok(editor.includes("import './MarkdownLiveEditor.css'"), 'Preserve case-sensitive editor CSS')
assert.ok(editor.includes("import './markdownEditor.css'"), 'Preserve separate modern editor skin')
assert.ok(editor.includes("import '@toast-ui/editor/dist/toastui-editor.css'"), 'Preserve vendor CSS')
const vendorCss = fs.readFileSync(path.join(frontend, 'node_modules/@toast-ui/editor/dist/toastui-editor.css'), 'utf8')
assert.equal(/\.(?:ant-|mnemox-|compact-calendar\b|panel-splitter\b|fade-in\b|scale-in\b|slide-in-right\b)/.test(vendorCss), false, 'Re-audit vendor dependencies if they adopt archived selector namespaces')
const tokens = fs.readFileSync(path.join(src, 'design/tokens.css'), 'utf8')
for (const name of ['--mx-border', '--mx-sunken', '--mx-text', '--mx-surface', '--mx-hairline', '--mx-ink']) {
  assert.ok(tokens.includes(`${name}:`), `${name} must be a real token`)
}
console.log(JSON.stringify({
  sourceFilesChecked: files.length,
  reachableModulesAndStyles: reached.size,
  routes,
  animationEvidence,
  dynamicEvidence,
  errors,
  limitation: 'Static source/import/string checks; no computed-style or light/dark/mobile visual acceptance.',
}, null, 2))
assert.deepEqual(errors, [], 'Legacy CSS contract violations')
