import type { SkillInput } from '../../../services/chatSkillsApi'

export const MAX_SKILL_IMPORT_BYTES = 200 * 1024
const RESERVED_SLUGS = new Set([
  'roadmap', 'review', 'plan', 'mindmap', 'diagram',
  'deepread', 'feynman', 'socratic', 'compare', 'quiz',
])

export interface ParsedSkillImport {
  draft: SkillInput
  warnings: string[]
}

function sanitizeSlug(raw: string, fallbackPrefix = 'skill'): string {
  let slug = raw
    .trim()
    .toLowerCase()
    .replace(/^\/+/, '')
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^[^a-z]+/, '')
    .replace(/-+/g, '-')
    .replace(/^[-_]+|[-_]+$/g, '')
    .slice(0, 32)
  if (slug.length < 2) slug = `${fallbackPrefix}-custom`
  if (RESERVED_SLUGS.has(slug)) {
    slug = `${slug.slice(0, 25)}-custom`
  }
  return slug.slice(0, 32)
}

function unquote(value: string): string {
  const s = value.trim()
  if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
    return s.slice(1, -1).trim()
  }
  return s
}

function parseFrontmatter(content: string): { meta: Record<string, string>; body: string } {
  const match = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/.exec(content)
  if (!match) return { meta: {}, body: content }
  const meta: Record<string, string> = {}
  for (const line of match[1].split(/\r?\n/)) {
    const kv = /^([a-zA-Z0-9_-]+)\s*:\s*(.*)$/.exec(line.trim())
    if (kv && kv[2].trim()) {
      meta[kv[1].toLowerCase()] = unquote(kv[2])
    }
  }
  return { meta, body: match[2].trim() }
}

function stripExt(filename: string): string {
  return filename.replace(/\.[^.]+$/, '')
}

export function parseSkillFileContent(filename: string, rawText: string): ParsedSkillImport {
  const text = rawText.replace(/^\uFEFF/, '').trim()
  if (!text) throw new Error('文件内容为空，无法解析 Skill')

  const warnings: string[] = []
  const ext = filename.toLowerCase().split('.').pop() || ''

  if (ext === 'json' || text.startsWith('{') || text.startsWith('[')) {
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch {
      throw new Error('JSON 格式不正确，无法导入 Skill')
    }
    const entry = Array.isArray(parsed) ? parsed[0] : parsed
    if (!entry || typeof entry !== 'object') {
      throw new Error('JSON 中未找到有效的 Skill 对象')
    }
    if (Array.isArray(parsed) && parsed.length > 1) {
      warnings.push(`文件包含 ${parsed.length} 个 Skill，已先载入第 1 个供审核保存`)
    }
    const obj = entry as Record<string, unknown>
    const rawName = typeof obj.name === 'string' && obj.name.trim() ? obj.name.trim() : stripExt(filename)
    const rawSlug = typeof obj.slug === 'string' && obj.slug.trim()
      ? obj.slug
      : (typeof obj.command === 'string' ? obj.command : rawName)
    const rawDesc = typeof obj.description === 'string' ? obj.description.trim() : ''
    const rawInst = typeof obj.instructions === 'string'
      ? obj.instructions.trim()
      : (typeof obj.prompt === 'string' ? obj.prompt.trim() : '')
    if (rawInst.length < 8) {
      throw new Error('Skill 指令内容过短（至少 8 个字符）')
    }
    const slug = sanitizeSlug(rawSlug, 'imported')
    if (rawInst.length > 6000) warnings.push('指令超过 6000 字上限，已自动截断')
    return {
      draft: {
        slug,
        name: rawName.slice(0, 100),
        description: rawDesc.slice(0, 500),
        instructions: rawInst.slice(0, 6000),
        enabled: obj.enabled !== false,
      },
      warnings,
    }
  }

  // Markdown / SKILL.md / plain text
  const { meta, body } = parseFrontmatter(text)
  const headingMatch = /^#\s+(.+)$/m.exec(body)
  const baseName = stripExt(filename)
  const name = (meta.name || meta.title || headingMatch?.[1]?.trim() || (baseName.toLowerCase() === 'skill' ? '导入的 Skill' : baseName)).slice(0, 100)
  const description = (meta.description || meta.summary || '').slice(0, 500)
  const instructions = body.trim()
  if (instructions.length < 8) {
    throw new Error('Skill 正文指令过短（至少 8 个字符）')
  }
  const slugSource = meta.slug || meta.command || meta.id || (baseName.toLowerCase() === 'skill' ? name : baseName)
  const slug = sanitizeSlug(slugSource, 'skill')
  if (instructions.length > 6000) warnings.push('指令超过 6000 字上限，已自动截断')
  if (RESERVED_SLUGS.has((meta.slug || meta.command || '').replace(/^\//, '').toLowerCase())) {
    warnings.push('原斜杠命令与内置 Skill 重名，已自动追加 -custom 后缀')
  }
  return {
    draft: {
      slug,
      name,
      description,
      instructions: instructions.slice(0, 6000),
      enabled: true,
    },
    warnings,
  }
}
