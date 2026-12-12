import { useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  getMaterialExtractionReport,
  type MaterialExtractionReport,
  type MaterialExtractionReportResponse,
} from '../../services/materialApi'
import s from './ExtractionReportPanel.module.css'

type ReportTone = 'success' | 'warning' | 'neutral'

const VERDICT_META: Record<string, { label: string; tone: ReportTone }> = {
  ok: { label: '解析良好', tone: 'success' },
  repair_with_map: { label: '已按字形映射修复', tone: 'warning' },
  clean: { label: '已清理', tone: 'success' },
  scanned: { label: '扫描件需要 OCR', tone: 'warning' },
}

const EMPTY_COPY = '这份资料还没有解析报告（可能是文本直接提取，未走 PDF 体检）'

type ReportState =
  | { status: 'loading' }
  | { status: 'ready'; data: MaterialExtractionReportResponse }
  | { status: 'error'; message: string }

function recordOf(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  return value as Record<string, unknown>
}

function reportOf(value: unknown): MaterialExtractionReport | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as MaterialExtractionReport)
    : null
}

function numberOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function formatCount(value: unknown): string {
  const number = numberOf(value)
  if (number == null) return '—'
  return String(Math.round(number)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

function formatPlain(value: unknown): string {
  const number = numberOf(value)
  return number == null ? '—' : String(number)
}

function formatPercent(value: unknown): string {
  const number = numberOf(value)
  return number == null ? '—' : `${(number * 100).toFixed(2)}%`
}

export function ExtractionReportPanel({
  materialId,
  open,
  onOpenChange,
}: {
  materialId: number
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

  const response = state.status === 'ready' ? state.data : null
  const report = response?.available ? reportOf(response.report) : null

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className={s.overlay} />
        <Dialog.Content className={s.sheet} data-testid="extraction-report-panel">
          <header className={s.head}>
            <div className={s.headText}>
              <Dialog.Title className={s.title}>解析质检</Dialog.Title>
              <Dialog.Description className="mx-visually-hidden">
                这份资料的 PDF 解析质量报告
              </Dialog.Description>
            </div>
            <Dialog.Close asChild>
              <button type="button" className={s.close} aria-label="关闭解析质检">
                <X aria-hidden />
              </button>
            </Dialog.Close>
          </header>

          <div className={s.body}>
            {state.status === 'loading' && <p className={s.muted}>正在读取解析报告…</p>}
            {state.status === 'error' && <p className={s.error}>{state.message}</p>}
            {state.status === 'ready' && !report && <p className={s.empty}>{EMPTY_COPY}</p>}
            {report && <ReportBody report={report} response={response!} />}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

function ReportBody({
  report,
  response,
}: {
  report: MaterialExtractionReport
  response: MaterialExtractionReportResponse
}) {
  const text = recordOf(report.text)
  const pages = recordOf(report.pages)
  const fonts = recordOf(report.fonts)
  const fontList = Array.isArray(fonts.fonts) ? fonts.fonts : []
  const strippedFonts = fontList.filter(
    font => (font as { has_to_unicode?: unknown })?.has_to_unicode === false,
  ).length
  const actions = Array.isArray(report.actions)
    ? report.actions.filter(
        (action): action is string => typeof action === 'string' && action.trim().length > 0,
      )
    : []
  const verdict = typeof report.verdict === 'string' ? report.verdict : ''
  const verdictMeta = VERDICT_META[verdict] ?? { label: '未知', tone: 'neutral' as const }
  const pageCount = numberOf(pages.pages) ?? numberOf(response.page_count)

  const stats = [
    { key: 'chars', label: '字数', value: formatCount(text.chars) },
    { key: 'pages', label: '页数', value: formatPlain(pageCount) },
    { key: 'image', label: '图像页', value: formatPlain(pages.image_only_pages) },
  ]

  const quality = [
    { key: 'rare', label: '坏字率', value: formatPercent(text.rare_ratio) },
    { key: 'map', label: '映射命中', value: formatPlain(text.map_hits) },
    { key: 'sparse', label: '稀疏页', value: formatPlain(pages.sparse_pages) },
    { key: 'fonts', label: '剥离字体数', value: String(strippedFonts) },
  ]

  return (
    <>
      <p className={s.verdict} data-tone={verdictMeta.tone} data-testid="extraction-verdict">
        <i className={s.dot} aria-hidden />
        <span>{verdictMeta.label}</span>
      </p>

      <div className={s.stats}>
        {stats.map(stat => (
          <div key={stat.key} className={s.stat} data-testid={`report-stat-${stat.key}`}>
            <span className={s.statValue}>{stat.value}</span>
            <span className={s.statLabel}>{stat.label}</span>
          </div>
        ))}
      </div>

      <section className={s.section}>
        <h3 className={s.sectionTitle}>建议</h3>
        {actions.length > 0 ? (
          <ul className={s.actions}>
            {actions.map((action, index) => (
              <li key={`${index}-${action}`}>{action}</li>
            ))}
          </ul>
        ) : (
          <p className={s.muted}>暂无额外建议</p>
        )}
      </section>

      <section className={s.section}>
        <h3 className={s.sectionTitle}>质量</h3>
        <dl className={s.quality}>
          {quality.map(item => (
            <div key={item.key} className={s.qualityRow} data-testid={`report-quality-${item.key}`}>
              <dt>{item.label}</dt>
              <dd>{item.value}</dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  )
}
