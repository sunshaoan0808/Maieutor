import { useState } from 'react'
import { ArrowUpRight, BookOpen, ChevronDown, Layers, Shuffle, Sparkles } from 'lucide-react'
import { tr, trf } from '../../i18n'
import type {
  ExamPatternGroup,
  ExamPatternMapResponse,
  PatternMapSourceRef,
} from '../../services/questionDistillationApi'
import s from './examPatternMapPanel.module.css'

export interface ExamPatternMapPanelProps {
  data: ExamPatternMapResponse | null | undefined
  onOpenMaterial?: (materialId: number) => void
  onPracticePattern?: (
    pattern: ExamPatternGroup,
    options?: { originalsOnly?: boolean; interleave?: boolean },
  ) => void
  className?: string
}

const DEFAULT_VISIBLE_COUNT = 5

function statusLabel(status: ExamPatternGroup['personal_status']): string {
  switch (status) {
    case 'needs_attention':
      return tr('重点留意')
    case 'steady':
      return tr('目前稳定')
    default:
      return tr('尚未练习')
  }
}

function sourceRefText(src: PatternMapSourceRef): string {
  const parts: string[] = []
  if (typeof src.year === 'number' && Number.isFinite(src.year)) {
    parts.push(String(src.year))
  }
  const ref = (src.item_no || src.locator || '').trim()
  if (ref) parts.push(ref)
  return parts.join(' ') || src.material_title
}

export function ExamPatternMapPanel({
  data,
  onOpenMaterial,
  onPracticePattern,
  className,
}: ExamPatternMapPanelProps) {
  const [excludedOpen, setExcludedOpen] = useState(false)
  const [expandedKey, setExpandedKey] = useState<string | null>(null)
  const [showAll, setShowAll] = useState(false)

  if (!data) return null
  const patterns = data.patterns ?? []
  const excluded = data.excluded_years ?? []
  const isDatedExam = data.has_year_dimension ?? ((data.comparable_years?.length ?? 0) > 0)
  const summaryCount = data.comparable_exam_materials > 0
    ? data.comparable_exam_materials
    : data.total_exam_materials
  const practiceCount = (data.total_practice_materials ?? 0) > 0
    ? (data.total_practice_materials ?? 0)
    : summaryCount

  if (patterns.length === 0 && summaryCount === 0 && practiceCount === 0 && excluded.length === 0) {
    return null
  }

  const headerSummary = isDatedExam
    ? trf('已汇总 {0} 份真题', [summaryCount])
    : practiceCount > 0
      ? trf('已汇总 {0} 份练习', [practiceCount])
      : trf('已归纳 {0} 类核心题型', [patterns.length])

  const visiblePatterns = showAll ? patterns : patterns.slice(0, DEFAULT_VISIBLE_COUNT)
  const hiddenCount = Math.max(0, patterns.length - DEFAULT_VISIBLE_COUNT)

  return (
    <section
      className={className ? `${s.panel} ${className}` : s.panel}
      data-exam-pattern-map="true"
      aria-label={isDatedExam ? tr('考法') : tr('题型')}
    >
      <div className={s.header}>
        <div className={s.coverageRow}>
          <span className={s.coverageSummary}>
            <Layers size={14} strokeWidth={1.6} aria-hidden />
            <span>{headerSummary}</span>
          </span>
          {excluded.length > 0 && (
            <button
              type="button"
              className={s.excludedToggle}
              aria-expanded={excludedOpen}
              onClick={() => setExcludedOpen(prev => !prev)}
            >
              <span>{trf('{0} 份待补全', [excluded.length])}</span>
              <ChevronDown
                size={12}
                strokeWidth={1.6}
                className={s.chevron}
                data-open={excludedOpen || undefined}
                aria-hidden
              />
            </button>
          )}
        </div>
      </div>

      {excludedOpen && excluded.length > 0 && (
        <div
          className={s.excludedPanel}
          data-excluded-years="open"
          aria-label={isDatedExam ? tr('待补全真题') : tr('待补全资料')}
        >
          <ul className={s.excludedList}>
            {excluded.map((item, idx) => (
              <li key={`${item.material_id}-${idx}`} className={s.excludedItem}>
                <span className={s.excludedTitle}>
                  {item.year != null ? `${item.year} · ` : ''}
                  {item.title}
                </span>
                <span className={s.excludedReason}>{item.reason}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {visiblePatterns.length > 0 && (
        <ul className={s.cardList}>
          {visiblePatterns.map(pattern => {
            const isExpanded = expandedKey === pattern.pattern_key
            return (
              <li
                key={pattern.pattern_key}
                className={s.card}
                data-pattern-card={pattern.pattern_key}
                data-expanded={isExpanded || undefined}
              >
                <div className={s.cardRow}>
                  <button
                    type="button"
                    className={s.cardSummaryBtn}
                    aria-expanded={isExpanded}
                    onClick={() =>
                      setExpandedKey(prev => (prev === pattern.pattern_key ? null : pattern.pattern_key))
                    }
                  >
                    <span className={s.lineOne}>
                      <span
                        className={s.statusDot}
                        data-status={pattern.personal_status}
                        title={statusLabel(pattern.personal_status)}
                        aria-label={statusLabel(pattern.personal_status)}
                      />
                      <span className={s.tag}>{pattern.capability_tag}</span>
                      {isDatedExam && pattern.year_coverage_label && (
                        <span className={s.yearPill}>{pattern.year_coverage_label}</span>
                      )}
                    </span>
                    {pattern.typical_condition_flip && (
                      <p className={s.lineTwo}>{pattern.typical_condition_flip}</p>
                    )}
                  </button>

                  <button
                    type="button"
                    className={s.practiceBtn}
                    onClick={() => onPracticePattern?.(pattern)}
                  >
                    <Sparkles size={12} strokeWidth={1.6} aria-hidden />
                    <span>{tr('练 1 题')}</span>
                  </button>
                </div>

                {isExpanded && (
                  <div className={s.expandedBody} data-pattern-details="open">
                    <div className={s.countsRow}>
                      {isDatedExam ? (
                        <>
                          <span className={s.countChip}>{trf('真题 {0}', [pattern.exam_count])}</span>
                          <span className={s.countChip}>{trf('教材 {0}', [pattern.textbook_count])}</span>
                        </>
                      ) : (
                        <>
                          {(pattern.exam_count > 0 || pattern.textbook_count === 0) && (
                            <span className={s.countChip}>{trf('练习题 {0}', [pattern.exam_count])}</span>
                          )}
                          {(pattern.textbook_count > 0 || pattern.exam_count === 0) && (
                            <span className={s.countChip}>{trf('教材 {0}', [pattern.textbook_count])}</span>
                          )}
                        </>
                      )}
                      <span
                        className={s.countChip}
                        data-tone={pattern.wrong_count > 0 ? 'wrong' : undefined}
                      >
                        {trf('错题 {0}', [pattern.wrong_count])}
                      </span>
                    </div>

                    {pattern.representative_sources.length > 0 && (
                      <div className={s.sourceList} aria-label={tr('原题出处')}>
                        {pattern.representative_sources.map(src => (
                          <button
                            key={src.question_source_id}
                            type="button"
                            className={s.sourceLink}
                            disabled={!onOpenMaterial}
                            title={src.stem_preview || src.material_title}
                            onClick={() => onOpenMaterial?.(src.material_id)}
                          >
                            <span>{trf('{0} · 查看原题', [sourceRefText(src)])}</span>
                            <ArrowUpRight size={11} strokeWidth={1.6} aria-hidden />
                          </button>
                        ))}
                      </div>
                    )}

                    <div className={s.secondaryActions}>
                      <button
                        type="button"
                        className={s.secondaryBtn}
                        onClick={() => onPracticePattern?.(pattern, { originalsOnly: true })}
                      >
                        <BookOpen size={12} strokeWidth={1.6} aria-hidden />
                        <span>{tr('只练原题')}</span>
                      </button>
                      {data.interleaving_available && (
                        <button
                          type="button"
                          className={s.secondaryBtn}
                          onClick={() => onPracticePattern?.(pattern, { interleave: true })}
                        >
                          <Shuffle size={12} strokeWidth={1.6} aria-hidden />
                          <span>{tr('混排易混题')}</span>
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}

      {hiddenCount > 0 && (
        <button
          type="button"
          className={s.expandAllBtn}
          aria-expanded={showAll}
          onClick={() => setShowAll(prev => !prev)}
        >
          <span>
            {isDatedExam
              ? (showAll ? tr('收起其余考法') : trf('展开其余 {0} 类考法', [hiddenCount]))
              : (showAll ? tr('收起其余题型') : trf('展开其余 {0} 类题型', [hiddenCount]))}
          </span>
          <ChevronDown
            size={13}
            strokeWidth={1.6}
            className={s.chevron}
            data-open={showAll || undefined}
            aria-hidden
          />
        </button>
      )}
    </section>
  )
}
