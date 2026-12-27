import { useMemo, useState } from 'react'
import {
  AlertCircle,
  ArrowRight,
  Ban,
  BookOpen,
  Clock,
  Compass,
  Eye,
  MessageSquareText,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { tr, trf } from '../../i18n'
import s from './learnerDnaPage.module.css'

interface ParsedDirective {
  label: string
  badge: string | null
  body: string
  isGuardrail: boolean
  listMode: 'avoid' | 'spots' | 'shifts' | 'shots' | null
}

interface ParsedPrompt {
  bannerTitle: string | null
  bannerNote: string | null
  profileDirectives: ParsedDirective[]
  guardrailDirectives: ParsedDirective[]
  fallbackLines: string[]
}

/**
 * Split a string on Chinese/ASCII semicolons only at parenthesis depth 0 so
 * parenthetical explanations like "(如 A；B)" stay intact.
 */
function splitTopLevelSemicolons(input: string): string[] {
  const result: string[] = []
  let depth = 0
  let start = 0
  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i]
    if (ch === '（' || ch === '(' || ch === '【' || ch === '[') {
      depth += 1
    } else if (ch === '）' || ch === ')' || ch === '】' || ch === ']') {
      depth = Math.max(0, depth - 1)
    } else if ((ch === '；' || ch === ';') && depth === 0) {
      const part = input.slice(start, i).trim()
      if (part) result.push(part)
      start = i + 1
    }
  }
  const tail = input.slice(start).trim()
  if (tail) result.push(tail)
  return result
}

function splitTrailingScope(text: string): { main: string; scope: string | null } {
  const m = text.match(/^(.*?)[（(]([^（）()]{2,36})[）)]\s*$/)
  if (!m) return { main: text, scope: null }
  const main = m[1].trim()
  const scope = m[2].trim()
  if (main.length < 8) return { main: text, scope: null }
  return { main, scope }
}

function splitLeadColon(text: string): { lead: string | null; body: string } {
  const idx = text.search(/[：:]/)
  if (idx >= 3 && idx <= 28 && idx < text.length - 4) {
    return { lead: text.slice(0, idx).trim(), body: text.slice(idx + 1).trim() }
  }
  return { lead: null, body: text }
}

const GUARDRAIL_KEYS = new Set([
  '跨章节自然承接',
  '篇幅与节奏运用',
  '边界',
  '独立复测边界',
])

function detectListMode(label: string): ParsedDirective['listMode'] {
  if (label.includes('避免')) return 'avoid'
  if (label.includes('易卡点') || label.includes('盲区')) return 'spots'
  if (label.includes('思维模型')) return 'shifts'
  if (label.includes('校准')) return 'shots'
  return null
}

function parseRenderedPrompt(raw: string): ParsedPrompt {
  const lines = (raw || '')
    .split(/\r?\n/)
    .map(l => l.trim())
    .filter(Boolean)

  let bannerTitle: string | null = null
  let bannerNote: string | null = null
  const profileDirectives: ParsedDirective[] = []
  const guardrailDirectives: ParsedDirective[] = []
  const fallbackLines: string[] = []

  for (const line of lines) {
    // Match 【标题（副注）】 or ## Markdown header on the first heading line
    const bracketMatch = line.match(/^【(.+?)】$/)
    if (bracketMatch && !bannerTitle) {
      const inner = bracketMatch[1].trim()
      const noteMatch = inner.match(/^(.*?)[（(](.+)[）)]$/)
      if (noteMatch) {
        bannerTitle = noteMatch[1].trim()
        bannerNote = noteMatch[2].trim()
      } else {
        bannerTitle = inner
      }
      continue
    }

    const mdHeadMatch = line.match(/^#{1,3}\s+(.+)$/)
    if (mdHeadMatch && !bannerTitle) {
      bannerTitle = mdHeadMatch[1].trim()
      continue
    }

    // Match structured bullet: "- 标签（可选说明）：正文"
    const bulletMatch = line.match(/^[-•*]\s+(.+)$/)
    if (bulletMatch) {
      const content = bulletMatch[1].trim()
      const colonIdx = content.search(/[：:]/)
      if (colonIdx > 0 && colonIdx <= 36) {
        const rawLabel = content.slice(0, colonIdx).trim()
        const body = content.slice(colonIdx + 1).trim()
        const noteMatch = rawLabel.match(/^(.*?)[（(](.+)[）)]$/)
        const label = noteMatch ? noteMatch[1].trim() : rawLabel
        const badge = noteMatch ? noteMatch[2].trim() : null
        const isGuardrail = GUARDRAIL_KEYS.has(label)
        const item: ParsedDirective = {
          label,
          badge,
          body,
          isGuardrail,
          listMode: detectListMode(label),
        }
        if (isGuardrail) guardrailDirectives.push(item)
        else profileDirectives.push(item)
        continue
      }
      fallbackLines.push(content)
      continue
    }

    fallbackLines.push(line)
  }

  return { bannerTitle, bannerNote, profileDirectives, guardrailDirectives, fallbackLines }
}

function directiveIcon(label: string, isGuardrail: boolean) {
  if (isGuardrail) return <ShieldCheck size={13.5} strokeWidth={1.5} aria-hidden />
  if (label.includes('吸收')) return <BookOpen size={13.5} strokeWidth={1.5} aria-hidden />
  if (label.includes('沟通') || label.includes('基调')) return <MessageSquareText size={13.5} strokeWidth={1.5} aria-hidden />
  if (label.includes('避免')) return <Ban size={13.5} strokeWidth={1.5} aria-hidden />
  if (label.includes('呈现')) return <Eye size={13.5} strokeWidth={1.5} aria-hidden />
  if (label.includes('卡点') || label.includes('盲区')) return <AlertCircle size={13.5} strokeWidth={1.5} aria-hidden />
  if (label.includes('节奏')) return <Clock size={13.5} strokeWidth={1.5} aria-hidden />
  if (label.includes('思维')) return <Compass size={13.5} strokeWidth={1.5} aria-hidden />
  return <Sparkles size={13.5} strokeWidth={1.5} aria-hidden />
}

function directiveTone(label: string, isGuardrail: boolean): 'warning' | 'plum' | 'muted' | undefined {
  if (isGuardrail) return 'muted'
  if (label.includes('避免')) return 'warning'
  if (label.includes('思维')) return 'plum'
  return undefined
}

function DirectiveCard({ item }: { item: ParsedDirective }) {
  const tone = directiveTone(item.label, item.isGuardrail)
  const parts = item.listMode ? splitTopLevelSemicolons(item.body) : []

  return (
    <article
      className={s.promptBlock}
      data-guardrail={item.isGuardrail ? 'true' : undefined}
      data-tone={tone}
    >
      <div className={s.promptBlockHead}>
        <span className={s.promptBlockTitle} data-tone={tone}>
          {directiveIcon(item.label, item.isGuardrail)}
          <span>{item.label}</span>
        </span>
        {item.badge && <span className={s.promptBlockBadge}>{item.badge}</span>}
      </div>

      {item.listMode === 'avoid' && parts.length > 0 ? (
        <ul className={s.promptSubList}>
          {parts.map((entry, idx) => (
            <li key={idx} className={s.promptAvoidItem}>
              <Ban size={12} strokeWidth={1.6} className={s.promptAvoidIcon} aria-hidden />
              <span>{entry}</span>
            </li>
          ))}
        </ul>
      ) : item.listMode === 'spots' && parts.length > 0 ? (
        <ul className={s.promptSpotList}>
          {parts.map((entry, idx) => {
            const { main, scope } = splitTrailingScope(entry)
            const { lead, body } = splitLeadColon(main)
            return (
              <li key={idx} className={s.promptSpotItem}>
                <p className={s.promptSpotText}>
                  {lead && <strong className={s.promptSpotLead}>{lead}：</strong>}
                  <span>{body}</span>
                </p>
                {scope && <span className={s.promptScopePill}>{scope}</span>}
              </li>
            )
          })}
        </ul>
      ) : item.listMode === 'shifts' && parts.length > 0 ? (
        <ul className={s.promptShiftList}>
          {parts.map((entry, idx) => {
            const [rawFrom, rawTo] = entry.split(/\s*→\s*/)
            if (rawFrom && rawTo) {
              const fromText = rawFrom.replace(/^当前惯性\s*=\s*/, '').trim()
              const toText = rawTo.replace(/^轻推方向\s*=\s*/, '').trim()
              return (
                <li key={idx} className={s.promptShiftItem}>
                  <span className={s.promptShiftFrom}>{fromText}</span>
                  <ArrowRight size={12.5} strokeWidth={1.6} className={s.promptShiftArrow} aria-hidden />
                  <span className={s.promptShiftTo}>{toText}</span>
                </li>
              )
            }
            return (
              <li key={idx} className={s.promptPlainItem}>
                {entry}
              </li>
            )
          })}
        </ul>
      ) : item.listMode === 'shots' && parts.length > 0 ? (
        <ul className={s.promptSpotList}>
          {parts.map((entry, idx) => (
            <li key={idx} className={s.promptPlainItem}>
              {entry}
            </li>
          ))}
        </ul>
      ) : (
        <p className={s.promptBlockProse}>{item.body}</p>
      )}
    </article>
  )
}

export function CoachPromptInspector({ prompt }: { prompt: string }) {
  const [mode, setMode] = useState<'structured' | 'raw'>('structured')
  const parsed = useMemo(() => parseRenderedPrompt(prompt), [prompt])
  const totalBlocks = parsed.profileDirectives.length + parsed.guardrailDirectives.length
  const charCount = prompt.trim().length

  return (
    <div className={s.promptInspector}>
      <div className={s.promptToolbar}>
        <div className={s.promptSegmented} role="tablist" aria-label={tr('指令查看方式')}>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'structured'}
            className={s.promptSegBtn}
            data-active={mode === 'structured' ? 'true' : undefined}
            onClick={() => setMode('structured')}
          >
            {tr('结构化阅读')}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'raw'}
            className={s.promptSegBtn}
            data-active={mode === 'raw' ? 'true' : undefined}
            onClick={() => setMode('raw')}
          >
            {tr('原始文本')}
          </button>
        </div>

        <span className={s.promptMetaCount}>
          {totalBlocks > 0
            ? trf('{0} 条指令 · 约 {1} 字', [totalBlocks, charCount])
            : trf('约 {0} 字', [charCount])}
        </span>
      </div>

      {mode === 'raw' ? (
        <pre className={s.promptPre}>{prompt}</pre>
      ) : (
        <div className={s.promptStructured}>
          {parsed.bannerTitle && (
            <div className={s.promptBanner}>
              <div className={s.promptBannerTitle}>{parsed.bannerTitle}</div>
              {parsed.bannerNote && (
                <div className={s.promptBannerNote}>{parsed.bannerNote}</div>
              )}
            </div>
          )}

          {parsed.profileDirectives.length > 0 && (
            <div className={s.promptGroup}>
              {parsed.profileDirectives.map((item, idx) => (
                <DirectiveCard key={`${item.label}-${idx}`} item={item} />
              ))}
            </div>
          )}

          {parsed.guardrailDirectives.length > 0 && (
            <div className={s.promptGuardrailSection}>
              <div className={s.promptGroupLabel}>{tr('教练内置执行护栏')}</div>
              <div className={s.promptGroup}>
                {parsed.guardrailDirectives.map((item, idx) => (
                  <DirectiveCard key={`${item.label}-${idx}`} item={item} />
                ))}
              </div>
            </div>
          )}

          {parsed.fallbackLines.length > 0 && (
            <div className={s.promptGroup}>
              {parsed.fallbackLines.map((line, idx) => (
                <article key={idx} className={s.promptBlock}>
                  <p className={s.promptBlockProse}>{line}</p>
                </article>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
