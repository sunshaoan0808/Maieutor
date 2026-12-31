import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'

const __filename = fileURLToPath(import.meta.url)
const CACHE_DIR = path.resolve(path.dirname(__filename), '../node_modules/.cache/mnemox-ui-i18n')
const CACHE_VERSION = crypto
  .createHash('sha256')
  .update(fs.readFileSync(__filename))
  .update(ts.version)
  .digest('hex')
  .slice(0, 16)
const PRINTER = ts.createPrinter({ newLine: ts.NewLineKind.LineFeed })
const memoryCache = new Map()
let cacheDirReady = false

function readTransformCache(cacheKey) {
  if (memoryCache.has(cacheKey)) return memoryCache.get(cacheKey)
  const filePath = path.join(CACHE_DIR, `${cacheKey}.json`)
  try {
    const parsed = JSON.parse(fs.readFileSync(filePath, 'utf8'))
    memoryCache.set(cacheKey, parsed)
    return parsed
  } catch {
    return null
  }
}

function writeTransformCache(cacheKey, entry) {
  memoryCache.set(cacheKey, entry)
  const filePath = path.join(CACHE_DIR, `${cacheKey}.json`)
  const tmpPath = path.join(CACHE_DIR, `${cacheKey}.${process.pid}.${Math.random().toString(36).slice(2)}.tmp`)
  try {
    if (!cacheDirReady) {
      fs.mkdirSync(CACHE_DIR, { recursive: true })
      cacheDirReady = true
    }
    fs.writeFileSync(tmpPath, JSON.stringify(entry))
    fs.renameSync(tmpPath, filePath)
  } catch {
    try {
      fs.rmSync(tmpPath, { force: true })
    } catch {
      // Ignore cleanup errors on concurrent workers.
    }
  }
}

const CJK_RE = /[\u3400-\u9fff]/
const DISPLAY_ATTRS = new Set([
  'aria-label', 'ariaLabel', 'title', 'alt', 'placeholder', 'label', 'description', 'desc', 'hint',
  'body', 'caption', 'confirmLabel', 'cancelLabel', 'unit', 'foot', 'lead', 'suffix', 'meta', 'asideLabel',
])
const DISPLAY_PROPS = new Set([
  'label', 'title', 'description', 'desc', 'hint', 'placeholder', 'caption', 'message',
  'emptyText', 'emptyLabel', 'ariaLabel', 'confirmLabel', 'cancelLabel', 'unit',
  'foot', 'group', 'body', 'text', 'detail', 'lead', 'suffix', 'meta', 'asideLabel',
  'completed', 'started', 'abandoned', 'expired', 'manual', 'superseded', 'prompt', 'ask',
])
const DISPLAY_MAP_VARS = new Set([
  'FEEDBACK_NOTES', 'TIMELINE', 'SOURCE_KIND', 'ORDER', 'TASK_TYPES', 'NOTE_TYPES', 'TITLE',
  'STOP_TOAST', 'STATUS_LABEL', 'STATUS', 'LEARNING_STATUS', 'RELATION_LABEL', 'LEVEL_LABEL',
  'TYPE_LABEL', 'DECL_LABEL', 'CREATOR', 'SOURCE', 'WEEK', 'WEEKDAY', 'SOURCE_LABEL',
  'JOB_STATUS', 'JOB_ERRORS', 'RECALL_REASONS', 'MASTERY', 'SORTS', 'PERIODS', 'QUEUE_LABEL',
  'TASK_KIND', 'DIFFICULTY_LABEL', 'EVIDENCE_LIMITATION_LABELS', 'NUDGE_FEEDBACK_COPY',
])
const DISPLAY_VARS = new Set([
  'label', 'title', 'description', 'hint', 'placeholder', 'caption', 'message',
  'text', 'statusText', 'emptyText', 'emptyLabel',
])

function hasCjk(value) {
  return typeof value === 'string' && CJK_RE.test(value)
}

function normalizeSource(value) {
  return String(value ?? '').replace(/\s+/g, ' ').trim()
}

function propName(node) {
  if (ts.isIdentifier(node) || ts.isStringLiteral(node)) return node.text
  return ''
}

function calleeName(node) {
  if (ts.isIdentifier(node)) return node.text
  if (ts.isPropertyAccessExpression(node)) {
    return `${calleeName(node.expression)}.${node.name.text}`
  }
  return ''
}

function localeFallbackBranch(node) {
  if (!ts.isConditionalExpression(node) || !ts.isBinaryExpression(node.condition)) return null
  const { left, operatorToken, right } = node.condition
  const isEq = operatorToken.kind === ts.SyntaxKind.EqualsEqualsEqualsToken
    || operatorToken.kind === ts.SyntaxKind.EqualsEqualsToken
  const isNeq = operatorToken.kind === ts.SyntaxKind.ExclamationEqualsEqualsToken
    || operatorToken.kind === ts.SyntaxKind.ExclamationEqualsToken
  if (!isEq && !isNeq) return null
  const matchesEn = (a, b) =>
    ts.isIdentifier(a) && a.text === 'locale' && ts.isStringLiteralLike(b) && b.text === 'en-US'
  if (!matchesEn(left, right) && !matchesEn(right, left)) return null
  // When an explicit `locale === 'en-US'` branch renders dedicated English JSX/text,
  // its opposite branch is Chinese-only and must not be audited or wrapped as missing English copy.
  return isEq ? 'false' : 'true'
}

function preserveJsxWhitespace(raw, expr, factory) {
  const leading = raw.match(/^\s*/)?.[0] ?? ''
  const trailing = raw.match(/\s*$/)?.[0] ?? ''
  const core = raw.slice(leading.length, raw.length - trailing.length)
  if (!core) return null
  let out = expr
  if (leading) out = factory.createBinaryExpression(factory.createStringLiteral(leading), factory.createToken(ts.SyntaxKind.PlusToken), out)
  if (trailing) out = factory.createBinaryExpression(out, factory.createToken(ts.SyntaxKind.PlusToken), factory.createStringLiteral(trailing))
  return factory.createJsxExpression(undefined, out)
}

function templateToCall(node, factory) {
  let source = node.head.text
  const values = []
  node.templateSpans.forEach((span, i) => {
    source += `{${i}}${span.literal.text}`
    values.push(span.expression)
  })
  return factory.createCallExpression(
    factory.createIdentifier('__mxTf'),
    undefined,
    [factory.createStringLiteral(source), factory.createArrayLiteralExpression(values)],
  )
}

export function collectUiStrings(code, id = 'file.tsx') {
  const kind = id.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS
  const sf = ts.createSourceFile(id, code, ts.ScriptTarget.Latest, true, kind)
  const out = new Set()

  function addLiteral(node) {
    if (ts.isStringLiteralLike(node) && hasCjk(node.text)) out.add(normalizeSource(node.text))
    if ((ts.isTemplateExpression(node) || ts.isNoSubstitutionTemplateLiteral(node))) {
      const text = ts.isNoSubstitutionTemplateLiteral(node)
        ? node.text
        : node.head.text + node.templateSpans.map((s, i) => `{${i}}${s.literal.text}`).join('')
      if (hasCjk(text)) out.add(normalizeSource(text))
    }
  }

  function visit(node) {
    const zhOnlyBranch = localeFallbackBranch(node)
    if (zhOnlyBranch) {
      visit(node.condition)
      visit(zhOnlyBranch === 'false' ? node.whenTrue : node.whenFalse)
      return
    }
    if (ts.isJsxText(node) && hasCjk(node.text)) {
      const text = normalizeSource(node.text)
      if (text) out.add(text)
    } else if (ts.isJsxAttribute(node) && DISPLAY_ATTRS.has(node.name.text)) {
      if (node.initializer && ts.isStringLiteral(node.initializer)) addLiteral(node.initializer)
    } else if (ts.isPropertyAssignment(node) && DISPLAY_PROPS.has(propName(node.name))) {
      addLiteral(node.initializer)
    } else if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && DISPLAY_VARS.has(node.name.text) && node.initializer) {
      addLiteral(node.initializer)
    } else if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && DISPLAY_MAP_VARS.has(node.name.text) && node.initializer) {
      const collectMap = child => {
        if (ts.isPropertyAssignment(child)) {
          collectMap(child.initializer)
          return
        }
        addLiteral(child)
        ts.forEachChild(child, collectMap)
      }
      collectMap(node.initializer)
    } else if (ts.isReturnStatement(node) && node.expression) {
      addLiteral(node.expression)
    } else if (ts.isCallExpression(node)) {
      const name = calleeName(node.expression)
      if (/^(toast|notify)\.(info|success|warning|error|evidence)$/.test(name)) addLiteral(node.arguments[0])
      if (name === 'getApiErrorMessage' && node.arguments[1]) addLiteral(node.arguments[1])
    } else if (ts.isConditionalExpression(node) && node.parent && ts.isJsxExpression(node.parent)) {
      addLiteral(node.whenTrue)
      addLiteral(node.whenFalse)
    } else if (ts.isJsxExpression(node) && node.expression && ts.isTemplateExpression(node.expression)) {
      addLiteral(node.expression)
    }
    ts.forEachChild(node, visit)
  }

  visit(sf)
  return out
}

export function uiI18nTransformPlugin() {
  return {
    name: 'mnemox-ui-i18n',
    enforce: 'pre',
    transform(code, id) {
      const cleanId = id.split('?')[0]
      if (!/\.(ts|tsx)$/.test(cleanId) || !cleanId.includes('/src/') || cleanId.includes('/src/i18n/')) return null
      if (!hasCjk(code)) return null

      const cacheKey = crypto
        .createHash('sha256')
        .update(CACHE_VERSION)
        .update('\0')
        .update(cleanId)
        .update('\0')
        .update(code)
        .digest('hex')
      const cached = readTransformCache(cacheKey)
      if (cached) {
        return cached.changed ? { code: cached.code, map: null } : null
      }

      const kind = cleanId.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS
      const sf = ts.createSourceFile(cleanId, code, ts.ScriptTarget.Latest, true, kind)
      let usedT = false
      let usedTf = false
      const factory = ts.factory

      const tCall = text => {
        usedT = true
        return factory.createCallExpression(factory.createIdentifier('__mxT'), undefined, [factory.createStringLiteral(text)])
      }
      const tfCall = node => {
        usedTf = true
        return templateToCall(node, factory)
      }
      const translateValue = node => {
        if (ts.isStringLiteralLike(node) && hasCjk(node.text)) return tCall(node.text)
        if (ts.isNoSubstitutionTemplateLiteral(node) && hasCjk(node.text)) return tCall(node.text)
        if (ts.isTemplateExpression(node)) {
          const source = node.head.text + node.templateSpans.map((s, i) => `{${i}}${s.literal.text}`).join('')
          if (hasCjk(source)) return tfCall(node)
        }
        return node
      }

      const transformer = context => {
        const translateDisplayTree = node => {
          if (ts.isPropertyAssignment(node)) {
            const next = translateDisplayTree(node.initializer)
            return next === node.initializer ? node : factory.updatePropertyAssignment(node, node.name, next)
          }
          const direct = translateValue(node)
          if (direct !== node) return direct
          return ts.visitEachChild(node, translateDisplayTree, context)
        }

        const visit = node => {
          const zhOnlyBranch = localeFallbackBranch(node)
          if (zhOnlyBranch) {
            const nextCond = ts.visitNode(node.condition, visit)
            const nextTrue = zhOnlyBranch === 'true' ? node.whenTrue : ts.visitNode(node.whenTrue, visit)
            const nextFalse = zhOnlyBranch === 'false' ? node.whenFalse : ts.visitNode(node.whenFalse, visit)
            if (nextCond === node.condition && nextTrue === node.whenTrue && nextFalse === node.whenFalse) return node
            return factory.updateConditionalExpression(
              node,
              nextCond,
              node.questionToken,
              nextTrue,
              node.colonToken,
              nextFalse,
            )
          }

          if (ts.isJsxText(node) && hasCjk(node.text)) {
            const core = node.text.trim()
            if (!core) return node
            return preserveJsxWhitespace(node.text, tCall(core), factory)
          }

          if (ts.isJsxAttribute(node) && DISPLAY_ATTRS.has(node.name.text) && node.initializer && ts.isStringLiteral(node.initializer) && hasCjk(node.initializer.text)) {
            return factory.updateJsxAttribute(
              node,
              node.name,
              factory.createJsxExpression(undefined, tCall(node.initializer.text)),
            )
          }

          if (ts.isPropertyAssignment(node) && DISPLAY_PROPS.has(propName(node.name))) {
            const next = translateValue(node.initializer)
            if (next !== node.initializer) return factory.updatePropertyAssignment(node, node.name, next)
          }

          if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && DISPLAY_VARS.has(node.name.text) && node.initializer) {
            const next = translateValue(node.initializer)
            if (next !== node.initializer) return factory.updateVariableDeclaration(node, node.name, node.exclamationToken, node.type, next)
          }

          if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && DISPLAY_MAP_VARS.has(node.name.text) && node.initializer) {
            const next = translateDisplayTree(node.initializer)
            if (next !== node.initializer) return factory.updateVariableDeclaration(node, node.name, node.exclamationToken, node.type, next)
          }

          if (ts.isReturnStatement(node) && node.expression) {
            const next = translateValue(node.expression)
            if (next !== node.expression) return factory.updateReturnStatement(node, next)
          }

          if (ts.isCallExpression(node)) {
            const name = calleeName(node.expression)
            let targetIndex = -1
            if (/^(toast|notify)\.(info|success|warning|error|evidence)$/.test(name)) targetIndex = 0
            if (name === 'getApiErrorMessage') targetIndex = 1
            if (targetIndex >= 0 && node.arguments[targetIndex]) {
              const nextArg = translateValue(node.arguments[targetIndex])
              if (nextArg !== node.arguments[targetIndex]) {
                const args = [...node.arguments]
                args[targetIndex] = nextArg
                return factory.updateCallExpression(node, node.expression, node.typeArguments, args)
              }
            }
          }

          if (ts.isConditionalExpression(node) && node.parent && ts.isJsxExpression(node.parent)) {
            const yes = translateValue(node.whenTrue)
            const no = translateValue(node.whenFalse)
            if (yes !== node.whenTrue || no !== node.whenFalse) {
              return factory.updateConditionalExpression(node, node.condition, node.questionToken, yes, node.colonToken, no)
            }
          }

          if (ts.isJsxExpression(node) && node.expression && ts.isTemplateExpression(node.expression)) {
            const source = node.expression.head.text + node.expression.templateSpans.map((s, i) => `{${i}}${s.literal.text}`).join('')
            if (hasCjk(source)) return factory.updateJsxExpression(node, tfCall(node.expression))
          }

          return ts.visitEachChild(node, visit, context)
        }
        return root => ts.visitNode(root, visit)
      }

      const result = ts.transform(sf, [transformer])
      let transformed = result.transformed[0]
      result.dispose()
      if (!usedT && !usedTf) {
        writeTransformCache(cacheKey, { changed: false })
        return null
      }

      const imports = []
      if (usedT) imports.push(factory.createImportSpecifier(false, factory.createIdentifier('tr'), factory.createIdentifier('__mxT')))
      if (usedTf) imports.push(factory.createImportSpecifier(false, factory.createIdentifier('trf'), factory.createIdentifier('__mxTf')))
      const i18nImport = factory.createImportDeclaration(
        undefined,
        factory.createImportClause(false, undefined, factory.createNamedImports(imports)),
        factory.createStringLiteral('@/i18n'),
      )
      transformed = factory.updateSourceFile(transformed, [i18nImport, ...transformed.statements])
      const outputCode = PRINTER.printFile(transformed)
      writeTransformCache(cacheKey, { changed: true, code: outputCode })
      return { code: outputCode, map: null }
    },
  }
}
