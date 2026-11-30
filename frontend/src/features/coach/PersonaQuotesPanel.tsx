import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { BookMarked, ChevronDown, ChevronRight, Globe, Plus, Trash2 } from 'lucide-react'
import { Badge, Button, Checkbox, Input, Select, Textarea, toast } from '../../ui'
import {
  addPersonaQuotes,
  deletePersonaQuote,
  discoverPersonaQuotes,
  listPersonaQuotes,
  type CoachQuoteScene,
  type DiscoveredQuoteCandidate,
} from '../../services/coachApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { qk } from '../../app/queryClient'
import s from './personaImport.module.css'

const SCENE_LABELS: Record<CoachQuoteScene, string> = {
  low_motivation: '想摆烂 / 低动力',
  frustration: '卡题 / 受挫',
  comeback: '断更回归',
  breakthrough: '突破 / 坚持成果',
  calm_focus: '定心开局',
  general: '通用',
}

const SCENE_OPTIONS = (Object.entries(SCENE_LABELS) as Array<[CoachQuoteScene, string]>).map(
  ([value, label]) => ({ value, label }),
)

export function PersonaQuotesPanel({
  personaId,
  personaName,
  quoteCount = 0,
}: {
  personaId: string
  personaName: string
  quoteCount?: number
}) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [batchText, setBatchText] = useState('')
  const [source, setSource] = useState(personaName)
  const [scene, setScene] = useState<CoachQuoteScene>('low_motivation')
  const [adding, setAdding] = useState(false)

  const [discoverQuery, setDiscoverQuery] = useState('')
  const [discovering, setDiscovering] = useState(false)
  const [candidates, setCandidates] = useState<DiscoveredQuoteCandidate[]>([])
  const [picked, setPicked] = useState<Record<number, boolean>>({})
  const [savingDiscovered, setSavingDiscovered] = useState(false)

  const queryKey = ['coach', 'persona-quotes', personaId] as const
  const quotesQuery = useQuery({
    queryKey,
    queryFn: () => listPersonaQuotes(personaId),
    enabled: open && typeof listPersonaQuotes === 'function',
    staleTime: 20_000,
  })

  const refresh = async () => {
    await qc.invalidateQueries({ queryKey })
    await qc.invalidateQueries({ queryKey: qk.coachPersonas })
  }

  const submitBatch = async () => {
    const lines = batchText
      .split(/\r?\n/)
      .map(line => line.replace(/^[-*•\d.\s、]+/, '').trim())
      .filter(line => line.length >= 4)
    if (lines.length === 0) {
      toast.warning('请先输入至少一条语录（每行一条）')
      return
    }
    setAdding(true)
    try {
      const res = await addPersonaQuotes(
        personaId,
        lines.map(content => ({
          content,
          source: source.trim() || personaName,
          scene,
          origin: 'custom',
        })),
      )
      setBatchText('')
      await refresh()
      const addedCount = res.added.length
      const skippedCount = res.skipped.length
      if (addedCount > 0) {
        toast.success(
          skippedCount > 0
            ? `已收进 ${addedCount} 条语录（跳过 ${skippedCount} 条重复或不适用内容）`
            : `已收进 ${addedCount} 条角色语录`,
        )
      } else {
        toast.warning('没有新增语录，请检查是否重复或包含不适宜内容')
      }
    } catch (e) {
      toast.error(getApiErrorMessage(e, '添加语录失败'))
    } finally {
      setAdding(false)
    }
  }

  const runDiscover = async () => {
    setDiscovering(true)
    try {
      const res = await discoverPersonaQuotes(personaId, discoverQuery.trim() || undefined, 6)
      setCandidates(res.candidates)
      const initial: Record<number, boolean> = {}
      res.candidates.forEach((_, idx) => { initial[idx] = true })
      setPicked(initial)
      if (res.candidates.length === 0) {
        toast.info('这次没搜到合适的公开原句，可以换个关键词试试')
      }
    } catch (e) {
      toast.error(getApiErrorMessage(e, '联网搜集失败，请检查联网搜索设置'))
    } finally {
      setDiscovering(false)
    }
  }

  const saveSelectedCandidates = async () => {
    const selected = candidates.filter((_, idx) => picked[idx])
    if (selected.length === 0) {
      toast.warning('请至少勾选一条要保存的语录')
      return
    }
    setSavingDiscovered(true)
    try {
      const res = await addPersonaQuotes(
        personaId,
        selected.map(item => ({
          content: item.content,
          source: item.source || personaName,
          scene: item.scene,
          origin: 'web',
        })),
      )
      setCandidates([])
      setPicked({})
      await refresh()
      toast.success(`已将 ${res.added.length} 条原句收入语录库`)
    } catch (e) {
      toast.error(getApiErrorMessage(e, '保存搜集语录失败'))
    } finally {
      setSavingDiscovered(false)
    }
  }

  const remove = async (quoteId: number) => {
    try {
      await deletePersonaQuote(personaId, quoteId)
      await refresh()
      toast.success('已移除语录')
    } catch (e) {
      toast.error(getApiErrorMessage(e, '删除失败'))
    }
  }

  const quotes = quotesQuery.data ?? []
  const displayCount = open && quotesQuery.data ? quotes.length : quoteCount

  return (
    <div className={s.quotePanel}>
      <button
        type="button"
        className={s.quotePanelHead}
        aria-expanded={open}
        onClick={() => setOpen(v => !v)}
      >
        {open ? <ChevronDown size={15} aria-hidden /> : <ChevronRight size={15} aria-hidden />}
        <BookMarked size={15} aria-hidden />
        <span className={s.quotePanelTitle}>
          「{personaName}」专属语录库
        </span>
        <Badge>{displayCount} 条</Badge>
        <span className={s.quotePanelHint}>按需静默检索 · 不占日常上下文</span>
      </button>

      {open && (
        <div className={s.quotePanelBody}>
          <p className={s.quoteExplain}>
            普通答疑时不会塞入这些语录；只有当你摆烂、卡题受挫、断更回归或攻克难关时，教练才按场景静默挑出 1 条（7 天内不重复），克制地化用为一两句短话。
          </p>

          <div className={s.quoteTools}>
            <div className={s.quoteSubcard}>
              <div className={s.quoteSubhead}>
                <strong>手动导入 / 批量粘贴</strong>
                <span>每行一条，支持直接粘贴书摘或台词</span>
              </div>
              <Textarea
                rows={3}
                value={batchText}
                onChange={e => setBatchText(e.target.value)}
                placeholder={'例如：\n我们都是小人，都想走出平凡的深渊。\n岂不闻天无绝人之路，只要我想走，路就在脚下。'}
              />
              <div className={s.quoteFormRow}>
                <div style={{ flex: '1 1 130px' }}>
                  <Input
                    aria-label="语录出处"
                    value={source}
                    onChange={e => setSource(e.target.value)}
                    placeholder="出处 / 角色名"
                  />
                </div>
                <div style={{ flex: '1 1 140px' }}>
                  <Select
                    ariaLabel="触发场景"
                    value={scene}
                    options={SCENE_OPTIONS}
                    onValueChange={v => setScene(v as CoachQuoteScene)}
                  />
                </div>
                <Button size="sm" icon={<Plus />} loading={adding} onClick={() => void submitBatch()}>
                  收入语录库
                </Button>
              </div>
            </div>

            <div className={s.quoteSubcard}>
              <div className={s.quoteSubhead}>
                <strong>联网搜集原著语录</strong>
                <span>搜到后先给你勾选审核，防止编造假台词</span>
              </div>
              <div className={s.quoteFormRow}>
                <div style={{ flex: 1 }}>
                  <Input
                    aria-label="搜集关键词"
                    value={discoverQuery}
                    onChange={e => setDiscoverQuery(e.target.value)}
                    placeholder={`留空默认搜「${personaName} 经典语录 坚持 原文」`}
                  />
                </div>
                <Button size="sm" variant="secondary" icon={<Globe />} loading={discovering} onClick={() => void runDiscover()}>
                  联网搜集
                </Button>
              </div>
              {candidates.length > 0 && (
                <div className={s.discoverList}>
                  {candidates.map((cand, idx) => (
                    <div key={idx} className={s.discoverItem}>
                      <Checkbox
                        label={cand.content}
                        checked={Boolean(picked[idx])}
                        onCheckedChange={v => setPicked(prev => ({ ...prev, [idx]: Boolean(v) }))}
                      />
                      <span className={s.discoverMeta}>
                        {SCENE_LABELS[cand.scene] || cand.scene}
                        {cand.source ? ` · ${cand.source}` : ''}
                      </span>
                    </div>
                  ))}
                  <div className={s.discoverActions}>
                    <Button size="sm" variant="ghost" onClick={() => setCandidates([])}>取消</Button>
                    <Button size="sm" variant="primary" loading={savingDiscovered} onClick={() => void saveSelectedCandidates()}>
                      保存已勾选语录
                    </Button>
                  </div>
                </div>
              )}
            </div>
          </div>

          {quotesQuery.isLoading ? (
            <p className={s.quoteEmpty}>正在读取语录库…</p>
          ) : quotes.length === 0 ? (
            <p className={s.quoteEmpty}>这个人格还没有专属语录，你可以直接粘贴几句最戳你的话，或者点上方联网搜集。</p>
          ) : (
            <ul className={s.quoteList}>
              {quotes.map(item => (
                <li key={item.id} className={s.quoteRow}>
                  <div className={s.quoteMain}>
                    <p className={s.quoteText}>「{item.content}」</p>
                    <div className={s.quoteMeta}>
                      <Badge>{SCENE_LABELS[item.scene] || item.scene}</Badge>
                      {item.source && <span>{item.source}</span>}
                      {item.use_count > 0 && <span>已用 {item.use_count} 次</span>}
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label="删除语录"
                    icon={<Trash2 />}
                    onClick={() => void remove(item.id)}
                  />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
