import { useEffect, useState } from 'react'
import { Dialog } from '../../ui/overlays'
import { Button } from '../../ui/controls'
import { Loader2, AlertCircle, CheckCircle2, AlertTriangle } from 'lucide-react'
import { getApiErrorMessage } from '../../services/apiClient'
import { getMaterialExtractionReport, type MaterialExtractionReport, type MaterialExtractionReportResponse } from '../../services/materialApi'
import s from './materials.module.css'

/** 结论映射：verdict -> {中文标签, 语气, 说明} */
const VERDICT_META: Record<string, { label: string; tone: 'success' | 'warning' | 'neutral'; desc: string }> = {
  ok: { label: '文字层正常', tone: 'success', desc: '文本提取准确，可直接用于检索与阅读。' },
  repair_with_map: { label: '已自动修正', tone: 'warning', desc: '通过字形映射自动修复了部分错字，建议抽查关键段落。' },
  needs_review: { label: '解析需复核', tone: 'warning', desc: '检出较多可疑字符，可能存在识别错误，建议人工核对关键内容。' },
  ocr_recommended: { label: '文字层不可靠，建议 OCR', tone: 'warning', desc: '原 PDF 文字层缺失或图像页占比过高，建议使用 OCR 重新识别。' },
}

type ReportState =
  | { status: 'loading' }
  | { status: 'ready'; data: MaterialExtractionReportResponse }
  | { status: 'error'; message: string }

function numberOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function formatCount(value: unknown): string {
  const n = numberOf(value)
  return n == null ? '—' : String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

function formatPercent(value: unknown): string {
  const n = numberOf(value)
  return n == null ? '—' : `${(n * 100).toFixed(2)}%`
}

function formatRatio(value: unknown): string {
  const n = numberOf(value)
  return n == null ? '—' : `${(n * 100).toFixed(2)}%`
}

export function ExtractionReportDialog({
  materialId,
  materialTitle,
  open,
  onOpenChange,
}: {
  materialId: number
  materialTitle: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const [state, setState] = useState<ReportState>({ status: 'loading' })

  useEffect(() => {
    if (!open) return
    let alive = true
    setState({ status: 'loading' })
    getMaterialExtractionReport(materialId)
      .then(data => {
        if (alive) setState({ status: 'ready', data })
      })
      .catch(error => {
        if (alive) {
          setState({
            status: 'error',
            message: getApiErrorMessage(error, '解析质检报告加载失败'),
          })
        }
      })
    return () => {
      alive = false
    }
  }, [materialId, open])

  const handleRetry = () => {
    if (!open) return
    setState({ status: 'loading' })
    getMaterialExtractionReport(materialId)
      .then(data => setState({ status: 'ready', data }))
      .catch(error => setState({ status: 'error', message: getApiErrorMessage(error, '解析质检报告加载失败') }))
  }

  const response = state.status === 'ready' ? state.data : null
  const report = response?.available ? (response.report as MaterialExtractionReport | null) : null
  const available = response?.available ?? false

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="解析质检报告"
      description={`资料：${materialTitle}`}
      width={34}
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </>
      }
    >
      <div className={s.qcReportRoot} data-testid="extraction-report-dialog">
        {state.status === 'loading' && (
          <div className={s.qcReportLoading} role="status" aria-live="polite">
            <Loader2 className={s.qcReportSpinner} aria-hidden />
            <span>正在读取解析报告…</span>
          </div>
        )}

        {state.status === 'error' && (
          <div className={s.qcReportError} role="alert">
            <AlertCircle aria-hidden />
            <p>{state.message}</p>
            <Button variant="secondary" size="sm" onClick={handleRetry} style={{ marginTop: 8 }}>
              重试
            </Button>
          </div>
        )}

        {state.status === 'ready' && !available && (
          <div className={s.qcReportEmpty} role="status">
            <AlertTriangle aria-hidden />
            <p>这份资料暂无解析质检报告</p>
          </div>
        )}

        {state.status === 'ready' && available && !report && (
          <div className={s.qcReportEmpty} role="status">
            <AlertTriangle aria-hidden />
            <p>报告数据为空</p>
          </div>
        )}

        {report && (
          <div className={s.qcReportContent} role="region" aria-label="解析质检详情">
            {/* 结论徽章 */}
            <section className={s.qcReportSection} aria-labelledby="qc-verdict-heading">
              <h3 id="qc-verdict-heading" className={s.qcReportSectionTitle}>结论</h3>
              <div className={s.qcReportVerdict}>
                <VerdictBadge verdict={report.verdict ?? ''} />
                <VerdictDesc verdict={report.verdict ?? ''} report={report} />
              </div>
            </section>

            {/* 文字准确率 */}
            <section className={s.qcReportSection} aria-labelledby="qc-text-heading">
              <h3 id="qc-text-heading" className={s.qcReportSectionTitle}>文字准确率</h3>
              <dl className={s.qcReportGrid}>
                <div className={s.qcReportGridRow}>
                  <dt>汉字数</dt>
                  <dd>{formatCount(report.text?.han_chars)}</dd>
                </div>
                <div className={s.qcReportGridRow}>
                  <dt>坏字命中</dt>
                  <dd>{formatCount(report.text?.rare_hits)}</dd>
                </div>
                <div className={s.qcReportGridRow}>
                  <dt>坏字率</dt>
                  <dd>{formatRatio(report.text?.rare_ratio)}</dd>
                </div>
                <div className={s.qcReportGridRow}>
                  <dt>文字准确率</dt>
                  <dd className={s.qcReportAccent}>{formatPercent(report.text?.rare_ratio != null ? 1 - report.text.rare_ratio : null)}</dd>
                </div>
                <div className={s.qcReportGridRow}>
                  <dt>映射修复命中</dt>
                  <dd>{formatCount(report.text?.map_hits)}</dd>
                </div>
                <div className={s.qcReportGridRow}>
                  <dt>总字符数</dt>
                  <dd>{formatCount(report.text?.chars)}</dd>
                </div>
                {report.text?.lexicon && (
                  <div className={s.qcReportGridRow}>
                    <dt>词库</dt>
                    <dd>{report.text.lexicon}</dd>
                  </div>
                )}
              </dl>
            </section>

            {/* 页面情况 */}
            {report.pages && (
              <section className={s.qcReportSection} aria-labelledby="qc-pages-heading">
                <h3 id="qc-pages-heading" className={s.qcReportSectionTitle}>页面情况</h3>
                <dl className={s.qcReportGrid}>
                  <div className={s.qcReportGridRow}>
                    <dt>总页数</dt>
                    <dd>{formatCount(report.pages.pages)}</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>扫描缺字层页数</dt>
                    <dd>{formatCount(report.pages.image_only_pages)}</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>扫描页占比</dt>
                    <dd>{formatRatio(report.pages.image_only_ratio)}</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>中位汉字/页</dt>
                    <dd>{formatCount(report.pages.median_han_per_page)}</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>稀疏页数</dt>
                    <dd>{formatCount(report.pages.sparse_pages)}</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>是否抽样</dt>
                    <dd>{report.pages.sampled ? '是' : '否'}</dd>
                  </div>
                </dl>
              </section>
            )}

            {/* 字体情况 */}
            {report.fonts && (
              <section className={s.qcReportSection} aria-labelledby="qc-fonts-heading">
                <h3 id="qc-fonts-heading" className={s.qcReportSectionTitle}>字体情况</h3>
                <dl className={s.qcReportGrid}>
                  <div className={s.qcReportGridRow}>
                    <dt>字体总数</dt>
                    <dd>{formatCount(report.fonts.font_count)}</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>剥离字形数</dt>
                    <dd>{formatCount(report.fonts.stripped_fonts)}</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>Identity 顺序数</dt>
                    <dd>{formatCount(report.fonts.identity_ordering)}</dd>
                  </div>
                </dl>
                {report.fonts.fonts && report.fonts.fonts.length > 0 && (
                  <div className={s.qcReportFontList}>
                    <h4 className={s.qcReportFontListTitle}>字体列表（前 5 个）</h4>
                    <ul className={s.qcReportFontListUl}>
                      {report.fonts.fonts.slice(0, 5).map((font, idx) => (
                        <li key={idx} className={s.qcReportFontItem}>
                          <span className={s.qcReportFontName}>
                            {font.base_font ?? `字体 ${idx + 1}`}
                          </span>
                          <span className={s.qcReportFontMeta}>
                            {font.has_to_unicode ? '✓ ToUnicode' : '✗ 无 ToUnicode'}
                            {font.subtype && ` · ${font.subtype}`}
                            {font.ordering && ` · Ordering: ${font.ordering}`}
                          </span>
                        </li>
                      ))}
                      {report.fonts.fonts.length > 5 && (
                        <li className={s.qcReportFontItem} style={{ color: 'var(--mx-text-3)', fontStyle: 'italic' }}>
                          共 {report.fonts.fonts.length} 个
                        </li>
                      )}
                    </ul>
                  </div>
                )}
              </section>
            )}

            {/* 自动修正 */}
            {report.repair && report.repair.applied && (
              <section className={s.qcReportSection} aria-labelledby="qc-repair-heading">
                <h3 id="qc-repair-heading" className={s.qcReportSectionTitle}>自动修正</h3>
                <dl className={s.qcReportGrid}>
                  <div className={s.qcReportGridRow}>
                    <dt>已应用</dt>
                    <dd>是</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>规则数</dt>
                    <dd>{formatCount(report.repair.rules)}</dd>
                  </div>
                  <div className={s.qcReportGridRow}>
                    <dt>修正处数</dt>
                    <dd>{formatCount(report.repair.total)}</dd>
                  </div>
                </dl>
              </section>
            )}

            {/* 建议动作 */}
            {report.actions && report.actions.length > 0 && (
              <section className={s.qcReportSection} aria-labelledby="qc-actions-heading">
                <h3 id="qc-actions-heading" className={s.qcReportSectionTitle}>建议动作</h3>
                <ul className={s.qcReportActions}>
                  {report.actions.map((action, idx) => (
                    <li key={idx} className={s.qcReportActionItem}>{action}</li>
                  ))}
                </ul>
              </section>
            )}

            {/* 错字样例 */}
            {report.text?.samples && report.text.samples.length > 0 && (
              <section className={s.qcReportSection} aria-labelledby="qc-samples-heading">
                <h3 id="qc-samples-heading" className={s.qcReportSectionTitle}>错字样例</h3>
                <ul className={s.qcReportSamples}>
                  {report.text.samples.slice(0, 10).map((sample, idx) => (
                    <li key={idx} className={s.qcReportSampleItem}>
                      <span className={s.qcReportSampleChar}>{sample.char}</span>
                      <div className={s.qcReportSampleMeta}>
                        <span className={s.qcReportSampleCount}>×{sample.count}</span>
                        {sample.context && (
                          <span className={s.qcReportSampleContext}>{sample.context}</span>
                        )}
                      </div>
                    </li>
                  ))}
                  {report.text.samples.length > 10 && (
                    <li className={s.qcReportSampleItem} style={{ color: 'var(--mx-text-3)', fontStyle: 'italic' }}>
                      还有 {report.text.samples.length - 10} 条
                    </li>
                  )}
                </ul>
              </section>
            )}
          </div>
        )}
      </div>
    </Dialog>
  )
}

function VerdictBadge({ verdict }: { verdict: string }) {
  const meta = VERDICT_META[verdict] ?? { label: '未知', tone: 'neutral' as const, desc: '' }
  const iconMap: Record<string, React.ReactNode> = {
    ok: <CheckCircle2 aria-hidden />,
    repair_with_map: <AlertTriangle aria-hidden />,
    needs_review: <AlertTriangle aria-hidden />,
    ocr_recommended: <AlertCircle aria-hidden />,
  }
  const Icon = iconMap[verdict] ?? <AlertCircle aria-hidden />
  return (
    <span className={`${s.qcReportBadge} ${s[`qcReportBadge${meta.tone.charAt(0).toUpperCase() + meta.tone.slice(1)}`]}`} data-tone={meta.tone}>
      <span className={s.qcReportBadgeIcon}>{Icon}</span>
      <span>{meta.label}</span>
    </span>
  )
}

function VerdictDesc({ verdict, report }: { verdict: string; report: MaterialExtractionReport }) {
  const meta = VERDICT_META[verdict] ?? { label: '未知', tone: 'neutral' as const, desc: '' }
  const ratio = numberOf(report.text?.rare_ratio)
  const repaired = report.repair?.applied && report.repair?.total ? `，已自动修正 ${report.repair.total} 处` : ''
  let desc = meta.desc
  if (verdict === 'needs_review' && ratio != null) {
    desc = `错字率 ${(ratio * 100).toFixed(2)}%${repaired}，需要定向校正。`
  } else if (verdict === 'ocr_recommended') {
    desc = `文字层缺失或图像页过多${repaired}，建议 OCR 兜底。`
  } else if (verdict === 'ok' && ratio != null) {
    desc = `文本准确率 ${Math.max(0, 100 - ratio * 100).toFixed(2)}%${repaired}。`
  }
  return <p className={s.qcReportBadgeDesc}>{desc}</p>
}