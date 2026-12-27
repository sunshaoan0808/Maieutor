import { useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type RefObject } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCheck, Library, Maximize, Palette, Search, Shuffle, SlidersHorizontal, Sparkles, Trash2, Waypoints, X, ZoomIn, ZoomOut } from 'lucide-react'
import { Button, Checkbox, Empty, IconButton, Input, Notice, Popover, Segmented, Select, Spinner, toast } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { aiTriageConcepts, batchReviewConcepts, getConceptGraph, type GraphEdge, type GraphNode } from '../../services/graphApi'
import { usePageChrome } from '../../app/shell/shellStore'
import { useIsCompact, usePrefersReducedMotion } from '../../app/useMediaQuery'
import { LEVEL_LABEL, pct } from '../mastery/masteryModel'
import { GraphCanvas, type GraphCanvasHandle, type GraphFocusFilter, type Insets } from './GraphCanvas'
import { GRAPH_QUERY_ROOT, GraphInspector } from './GraphInspector'
import {
  ALL_EDGE_GROUPS,
  DEFAULT_FILTERS,
  EDGE_GROUP_LABEL,
  graphSummary,
  isSparse,
  materialSlots,
  nodeLevel,
  parsePrefs,
  searchNodes,
  visibleGraph,
  type ColorMode,
  type EdgeGroup,
  type GraphPrefs,
} from './graphModel'
import s from './graph.module.css'

/*
 * 知识图谱 — every concept on one map, drawn as the learner's own ink:
 * colour says how well it's held, lines say what depends on what.
 * The global view shows the whole terrain; the local view follows the
 * selected concept and its neighbours, like Obsidian's local graph.
 * Selection, view and depth live in the URL so any concept is linkable.
 */

const PREFS_KEY = 'mx_graph_prefs'
const SPARSE_KEY = 'mx_graph_sparse_hint_dismissed'
const RAMP = [1, 2, 3, 4, 5] as const

type Mode = 'global' | 'local'

function readStored(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeStored(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* storage may be unavailable */
  }
}

function isEditable(t: EventTarget | null) {
  const el = t as HTMLElement | null
  return !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))
}

function SearchBox({
  nodes,
  onPick,
  inputRef,
}: {
  nodes: GraphNode[]
  onPick: (n: GraphNode) => void
  inputRef: RefObject<HTMLInputElement>
}) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [cursor, setCursor] = useState(0)
  const results = useMemo(() => searchNodes(nodes, query), [nodes, query])

  const pick = (n: GraphNode) => {
    onPick(n)
    setQuery('')
    setOpen(false)
    inputRef.current?.blur()
  }

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return
    if (e.key === 'ArrowDown') setCursor(c => Math.min(results.length - 1, c + 1))
    else if (e.key === 'ArrowUp') setCursor(c => Math.max(0, c - 1))
    else if (e.key === 'Enter' && results[cursor]) pick(results[cursor])
    else if (e.key === 'Escape') {
      setQuery('')
      setOpen(false)
      inputRef.current?.blur()
    } else return
    e.preventDefault()
    e.stopPropagation()
  }

  return (
    <div className={s.search} role="combobox" aria-expanded={open && results.length > 0} aria-haspopup="listbox">
      <Input
        ref={inputRef}
        size="sm"
        prefix={<Search />}
        placeholder="搜索知识点"
        aria-label="搜索知识点"
        aria-controls="graph-search-results"
        value={query}
        onChange={e => {
          setQuery(e.target.value)
          setCursor(0)
          setOpen(true)
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 120)}
        onKeyDown={onKeyDown}
        suffix={
          query ? (
            <IconButton label="清除" size="sm" noTooltip onClick={() => setQuery('')}>
              <X />
            </IconButton>
          ) : (
            <kbd className={s.slash}>/</kbd>
          )
        }
      />
      {open && query.trim() && (
        <ul id="graph-search-results" className={s.results} role="listbox" aria-label="搜索结果">
          {results.length === 0 ? (
            <li className={s.resultEmpty}>没有叫这个名字的知识点</li>
          ) : (
            results.map((n, i) => {
              const level = nodeLevel(n)
              return (
                <li key={n.id} role="option" aria-selected={i === cursor}>
                  <button
                    type="button"
                    className={s.result}
                    data-active={i === cursor || undefined}
                    onMouseDown={e => e.preventDefault()}
                    onMouseEnter={() => setCursor(i)}
                    onClick={() => pick(n)}
                  >
                    <i className={s.swatch} data-level={level} aria-hidden />
                    <span className={s.resultName}>{n.name}</span>
                    <span className={s.resultMeta}>{n.review_status === 'pending' ? '待确认' : level === 0 ? '未学' : pct(n.mastery)}</span>
                  </button>
                </li>
              )
            })
          )}
        </ul>
      )}
    </div>
  )
}

function FilterMenu({
  prefs,
  setPrefs,
  materials,
  materialId,
  setMaterial,
}: {
  prefs: GraphPrefs
  setPrefs: (p: GraphPrefs) => void
  materials: Array<{ id: number; title: string; concept_count: number }>
  materialId: number | null
  setMaterial: (id: number | null) => void
}) {
  const f = prefs.filters
  const set = (patch: Partial<typeof f>) => setPrefs({ ...prefs, filters: { ...f, ...patch } })
  const toggleGroup = (g: EdgeGroup, on: boolean) =>
    set({ edgeGroups: on ? ALL_EDGE_GROUPS.filter(x => x === g || f.edgeGroups.includes(x)) : f.edgeGroups.filter(x => x !== g) })
  const changed =
    !f.showPending || !f.showOrphans || f.edgeGroups.length !== ALL_EDGE_GROUPS.length || materialId !== null
  return (
    <Popover
      align="end"
      width={272}
      trigger={
        <Button size="sm" variant="secondary" icon={<SlidersHorizontal />} className={s.filterBtn} data-changed={changed || undefined}>
          筛选
        </Button>
      }
    >
      <div className={s.filters}>
        <p className={s.filterTitle}>显示</p>
        <Checkbox checked={f.showPending} onCheckedChange={v => set({ showPending: v })} label="待确认的知识点和关系" />
        <Checkbox checked={f.showOrphans} onCheckedChange={v => set({ showOrphans: v })} label="还没有连线的知识点" />
        <p className={s.filterTitle}>关系</p>
        {ALL_EDGE_GROUPS.map(g => (
          <Checkbox key={g} checked={f.edgeGroups.includes(g)} onCheckedChange={v => toggleGroup(g, v)} label={EDGE_GROUP_LABEL[g]} />
        ))}
        {materials.length > 0 && (
          <>
            <p className={s.filterTitle}>资料</p>
            <Select
              size="sm"
              ariaLabel="只看某份资料"
              value={materialId === null ? 'all' : String(materialId)}
              onValueChange={v => setMaterial(v === 'all' ? null : Number(v))}
              options={[
                { value: 'all', label: '全部资料' },
                ...materials.map(m => ({ value: String(m.id), label: m.title || `资料 ${m.id}`, hint: String(m.concept_count) })),
              ]}
            />
          </>
        )}
        {changed && (
          <Button
            size="sm"
            variant="ghost"
            className={s.filterReset}
            onClick={() => {
              setPrefs({ ...prefs, filters: DEFAULT_FILTERS })
              setMaterial(null)
            }}
          >
            恢复默认
          </Button>
        )}
      </div>
    </Popover>
  )
}

function Legend({
  colorMode,
  materials,
  slots,
}: {
  colorMode: ColorMode
  materials: Array<{ id: number; title: string }>
  slots: Map<number, number>
}) {
  const slotted = materials.filter(m => slots.has(m.id)).sort((a, b) => slots.get(a.id)! - slots.get(b.id)!)
  return (
    <div className={s.legend} aria-label="图例">
      {colorMode === 'mastery' ? (
        <span className={s.legendGroup}>
          <i className={s.keyHollow} aria-hidden />
          还没学
          <span className={s.legendRamp} aria-hidden>
            {RAMP.map(l => (
              <i key={l} style={{ '--c': `var(--g-m${l})` } as CSSProperties} title={LEVEL_LABEL[l]} />
            ))}
          </span>
          <span className={s.legendEnds}>
            不牢<span aria-hidden>→</span>扎实
          </span>
        </span>
      ) : (
        <span className={s.legendGroup}>
          {slotted.map(m => (
            <span key={m.id} className={s.legendItem} title={m.title}>
              <i className={s.keyDot} style={{ '--c': `var(--g-cat${slots.get(m.id)! + 1})` } as CSSProperties} aria-hidden />
              <span className={s.legendText}>{m.title}</span>
            </span>
          ))}
          <span className={s.legendItem}>
            <i className={s.keyDot} style={{ '--c': 'var(--g-other)' } as CSSProperties} aria-hidden />
            其他
          </span>
        </span>
      )}
      <span className={s.legendSep} aria-hidden />
      <span className={s.legendGroup}>
        <span className={s.legendItem}>
          <i className={s.keyArrow} aria-hidden />
          前置知识
        </span>
        <span className={s.legendItem}>
          <i className={s.keyLine} aria-hidden />
          相关
        </span>
        <span className={s.legendItem}>
          <i className={s.keyPendingRing} aria-hidden />
          <i className={s.keyPending} aria-hidden />
          待确认
        </span>
        <span className={s.legendItem}>
          <i className={s.keyNebula} aria-hidden />
          资料星云
        </span>
      </span>
    </div>
  )
}

function BatchCleanupPopover({
  pendingNodes,
  materialId,
  onDone,
}: {
  pendingNodes: GraphNode[]
  materialId: number | null
  onDone: () => void
}) {
  const [open, setOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false)
  const [aiBusy, setAiBusy] = useState(false)
  const [confirmClearAll, setConfirmClearAll] = useState(false)

  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase()
    if (!q) return pendingNodes
    return pendingNodes.filter(n => n.name.toLowerCase().includes(q))
  }, [pendingNodes, filter])

  const allFilteredSelected = filtered.length > 0 && filtered.every(n => selectedIds.has(n.id))

  const toggleOne = (id: number) => {
    setSelectedIds(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleAllFiltered = () => {
    setSelectedIds(prev => {
      const next = new Set(prev)
      if (allFilteredSelected) {
        filtered.forEach(n => next.delete(n.id))
      } else {
        filtered.forEach(n => next.add(n.id))
      }
      return next
    })
  }

  const runBatch = async (action: 'reject' | 'confirm', scope: 'selected' | 'all_pending') => {
    if (busy || aiBusy) return
    const ids = scope === 'selected' ? [...selectedIds] : []
    if (scope === 'selected' && ids.length === 0) return
    setBusy(true)
    try {
      const res = await batchReviewConcepts({
        action,
        scope,
        concept_ids: ids,
        material_id: scope === 'all_pending' ? materialId : null,
      })
      toast.success(
        action === 'reject'
          ? `已将 ${res.affected_count} 项设为「不是知识点」`
          : `已批量确认 ${res.affected_count} 个知识点`,
      )
      setSelectedIds(new Set())
      setConfirmClearAll(false)
      setOpen(false)
      onDone()
    } catch (err) {
      toast.error(getApiErrorMessage(err, '批量处理失败，请稍后重试'))
    } finally {
      setBusy(false)
    }
  }

  const runAiTriage = async () => {
    if (busy || aiBusy || pendingNodes.length === 0) return
    setAiBusy(true)
    try {
      const res = await aiTriageConcepts({ material_id: materialId })
      const totalRejected = (res.rule_rejected || 0) + (res.ai_rejected || 0)
      if (res.status === 'rule_only') {
        toast.info(
          res.rule_rejected > 0
            ? `已通过规则清理 ${res.rule_rejected} 条非知识点（配置 AI 模型后可做语义判别）`
            : (res.message || '暂未配置可用 AI 模型，未能执行语义筛查'),
        )
      } else if (res.status === 'failed') {
        toast.error('AI 筛查暂时失败，请检查模型配置或稍后重试')
      } else {
        const parts: string[] = []
        if (res.ai_confirmed > 0) parts.push(`确认 ${res.ai_confirmed} 个知识点`)
        if (totalRejected > 0) parts.push(`过滤 ${totalRejected} 条非知识点`)
        if (res.remaining_pending > 0) parts.push(`剩余 ${res.remaining_pending} 项待确认`)
        toast.success(parts.length > 0 ? `AI 筛查完成：${parts.join('，')}` : 'AI 筛查完成，暂无需要调整的条目')
      }
      setSelectedIds(new Set())
      setConfirmClearAll(false)
      if (res.remaining_pending === 0) setOpen(false)
      onDone()
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'AI 智能筛查失败，请稍后重试'))
    } finally {
      setAiBusy(false)
    }
  }

  return (
    <Popover
      open={open}
      onOpenChange={next => {
        setOpen(next)
        if (!next) setConfirmClearAll(false)
      }}
      align="start"
      trigger={
        <button
          type="button"
          className={s.focusChip}
          data-tone="cleanup"
          aria-expanded={open}
          title="批量勾选清理非知识点，或一键清空待确认"
        >
          批量整理
        </button>
      }
    >
      <div className={s.batchPanel}>
        <div className={s.batchHead}>
          <strong>批量整理待确认（{pendingNodes.length}）</strong>
          <button
            type="button"
            className={s.batchSelectAll}
            onClick={toggleAllFiltered}
            disabled={filtered.length === 0 || aiBusy}
          >
            {allFilteredSelected ? '取消全选' : `全选 (${filtered.length})`}
          </button>
        </div>
        <div className={s.batchAiCard}>
          <div className={s.batchAiCopy}>
            <span className={s.batchAiTitle}>AI 自动辨别知识点</span>
            <span className={s.batchAiDesc}>新资料上传后会自动筛查，也可立即清理当前待确认项</span>
          </div>
          <Button
            size="sm"
            variant="primary"
            icon={<Sparkles size={13} />}
            disabled={busy || aiBusy || pendingNodes.length === 0}
            onClick={() => void runAiTriage()}
          >
            {aiBusy ? '筛查中…' : 'AI 智能筛查'}
          </Button>
        </div>
        <Input
          size="sm"
          prefix={<Search />}
          placeholder="筛选名称，如 单选题 / 故选…"
          value={filter}
          onChange={e => setFilter(e.target.value)}
        />
        <div className={s.batchList} role="list">
          {filtered.length === 0 ? (
            <p className={s.batchEmpty}>没有匹配的待确认项</p>
          ) : (
            filtered.slice(0, 120).map(node => (
              <div key={node.id} className={s.batchRow}>
                <Checkbox
                  checked={selectedIds.has(node.id)}
                  onCheckedChange={() => toggleOne(node.id)}
                  label={<span className={s.batchName} title={node.name}>{node.name}</span>}
                />
              </div>
            ))
          )}
        </div>
        <div className={s.batchActions}>
          <Button
            size="sm"
            variant="secondary"
            icon={<Trash2 size={13} />}
            disabled={busy || selectedIds.size === 0}
            onClick={() => void runBatch('reject', 'selected')}
          >
            不是知识点{selectedIds.size > 0 ? ` (${selectedIds.size})` : ''}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={<CheckCheck size={13} />}
            disabled={busy || selectedIds.size === 0}
            onClick={() => void runBatch('confirm', 'selected')}
          >
            确认{selectedIds.size > 0 ? ` (${selectedIds.size})` : ''}
          </Button>
        </div>
        <div className={s.batchDangerRow}>
          {confirmClearAll ? (
            <>
              <span className={s.batchDangerHint}>将全部 {pendingNodes.length} 项待确认标为非知识点？</span>
              <div className={s.batchDangerBtns}>
                <Button size="sm" variant="danger" disabled={busy} onClick={() => void runBatch('reject', 'all_pending')}>
                  确认清空
                </Button>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => setConfirmClearAll(false)}>
                  取消
                </Button>
              </div>
            </>
          ) : (
            <button
              type="button"
              className={s.batchClearAllBtn}
              disabled={busy || pendingNodes.length === 0}
              onClick={() => setConfirmClearAll(true)}
            >
              一键清空全部待确认 ({pendingNodes.length})
            </button>
          )}
        </div>
      </div>
    </Popover>
  )
}

export function GraphPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const selectedId = Number(params.get('concept')) || null
  const mode: Mode = params.get('mode') === 'local' && selectedId !== null ? 'local' : 'global'
  const depth = Math.max(1, Math.min(3, Number(params.get('depth')) || 2))
  const materialId = Number(params.get('material')) || null
  const focusParam = params.get('focus')
  const focusFilter: GraphFocusFilter = focusParam === 'weak' || focusParam === 'pending' ? focusParam : 'all'
  const focusId = mode === 'local' ? selectedId : null

  const [prefs, setPrefsState] = useState<GraphPrefs>(() => parsePrefs(readStored(PREFS_KEY)))
  const setPrefs = (p: GraphPrefs) => {
    setPrefsState(p)
    writeStored(PREFS_KEY, JSON.stringify(p))
  }
  const [sparseDismissed, setSparseDismissed] = useState(() => readStored(SPARSE_KEY) === '1')
  const [highlightEdge, setHighlightEdge] = useState<number | null>(null)
  const reduced = usePrefersReducedMotion()
  const compact = useIsCompact()
  const [mapHeight, setMapHeight] = useState(0)
  const mapRef = useRef<HTMLDivElement>(null)
  const canvas = useRef<GraphCanvasHandle>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const pendingFocus = useRef<number | null>(null)

  usePageChrome({ title: '知识星图', bare: true })

  const globalQ = useQuery({
    queryKey: [...GRAPH_QUERY_ROOT, 'global'],
    queryFn: () => getConceptGraph(),
    staleTime: 60_000,
  })
  // Past the node cap, a material view has to come from the server to be complete.
  const serverMaterial = mode === 'global' && materialId !== null && !!globalQ.data?.truncated
  const materialQ = useQuery({
    queryKey: [...GRAPH_QUERY_ROOT, 'material', materialId],
    queryFn: () => getConceptGraph({ materialId }),
    enabled: serverMaterial,
    staleTime: 60_000,
  })
  const localQ = useQuery({
    queryKey: [...GRAPH_QUERY_ROOT, 'local', focusId, depth],
    queryFn: () => getConceptGraph({ focusId, depth }),
    enabled: focusId !== null,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })

  const data = mode === 'local' ? (localQ.data ?? globalQ.data) : serverMaterial ? (materialQ.data ?? globalQ.data) : globalQ.data
  const busy = mode === 'local' ? localQ.isPlaceholderData || (!localQ.data && localQ.isFetching) : serverMaterial && !materialQ.data
  const allNodes = globalQ.data?.nodes ?? data?.nodes ?? []

  const keep = useMemo(() => new Set([selectedId, focusId].filter((x): x is number => x !== null)), [selectedId, focusId])
  const visible = useMemo(
    () => (data ? visibleGraph(data.nodes, data.edges, prefs.filters, keep, serverMaterial ? null : materialId) : { nodes: [] as GraphNode[], edges: [] as GraphEdge[] }),
    [data, prefs.filters, keep, materialId, serverMaterial],
  )
  const summary = useMemo(() => graphSummary(globalQ.data?.nodes ?? [], globalQ.data?.edges ?? []), [globalQ.data])
  const weakCount = useMemo(
    () => visible.nodes.filter(n => n.has_evidence && n.mastery < 55).length,
    [visible.nodes],
  )
  const pendingVisibleCount = useMemo(
    () => visible.nodes.filter(n => n.review_status === 'pending').length,
    [visible.nodes],
  )
  const slots = useMemo(() => materialSlots(globalQ.data?.materials ?? []), [globalQ.data])
  const selected = (selectedId !== null ? (data?.nodes.find(n => n.id === selectedId) ?? allNodes.find(n => n.id === selectedId)) : undefined) ?? null
  const panelOpen = selected !== null

  const setParam = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params)
    for (const [k, v] of Object.entries(patch)) {
      if (v === null) next.delete(k)
      else next.set(k, v)
    }
    setParams(next, { replace: true })
  }
  const select = (id: number | null) => {
    setHighlightEdge(null)
    setParam(id === null ? { concept: null, mode: null } : { concept: String(id) })
  }
  const toggleLocal = () => {
    if (mode === 'local') setParam({ mode: null })
    else if (selectedId !== null) setParam({ mode: 'local' })
    else toast.info('先点选一个知识点，再看它周围的局部图谱')
  }

  // A deep-linked concept outside the loaded graph: show it locally, or say it's gone.
  useEffect(() => {
    if (selectedId === null || !globalQ.data || mode === 'local') return
    if (globalQ.data.nodes.some(n => n.id === selectedId)) return
    if (globalQ.data.truncated) setParam({ mode: 'local' })
    else {
      toast.info('这个知识点已不在图谱里')
      select(null)
    }
  }, [selectedId, globalQ.data, mode])

  useEffect(() => {
    if (!localQ.error || focusId === null) return
    toast.error(getApiErrorMessage(localQ.error, '局部图谱没能加载'))
    setParam({ mode: null })
  }, [localQ.error])

  // Search may pick a concept that only becomes visible on the next render.
  useEffect(() => {
    const id = pendingFocus.current
    if (id === null || !visible.nodes.some(n => n.id === id)) return
    pendingFocus.current = null
    requestAnimationFrame(() => canvas.current?.focusNode(id))
  }, [visible.nodes])

  // “/” jumps to search; Esc closes the panel before the shell sees it.
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === '/' && !e.metaKey && !e.ctrlKey && !isEditable(e.target)) {
        e.preventDefault()
        searchRef.current?.focus()
      } else if (e.key === 'Escape' && !e.defaultPrevented && selectedId !== null && !isEditable(e.target) && !document.querySelector('[role="dialog"], [data-radix-popper-content-wrapper]')) {
        e.preventDefault()
        select(null)
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [selectedId, params])

  const insets: Insets = useMemo(
    () => ({ top: 16, right: panelOpen && !compact ? 392 : 16, bottom: compact && panelOpen ? Math.round(mapHeight * 0.5) + 16 : 100, left: 16 }),
    [compact, panelOpen, mapHeight],
  )

  const stage = (() => {
    if (!data) {
      if (globalQ.isError)
        return (
          <div className={s.center}>
            <Notice tone="danger" title="图谱没能加载" actions={<Button size="sm" onClick={() => void globalQ.refetch()}>重试</Button>}>
              {getApiErrorMessage(globalQ.error, '请稍后再试')}
            </Notice>
          </div>
        )
      return (
        <div className={s.center} aria-busy="true">
          <Spinner size={20} />
          <span className={s.loadingText}>正在展开图谱…</span>
        </div>
      )
    }
    if (globalQ.data && globalQ.data.nodes.length === 0)
      return (
        <div className={s.center}>
          <Empty
            icon={<Waypoints />}
            title="图谱还是空的"
            body="在资料库上传教材、记下错题或和教练对话后，里面的知识点会自动出现在这里，并按前置和相关关系连成网。"
            actions={
              <Button size="sm" variant="secondary" icon={<Library />} onClick={() => navigate('/materials')}>
                去资料库
              </Button>
            }
          />
        </div>
      )
    return null
  })()

  const showCanvas = !stage
  const filteredEmpty = showCanvas && visible.nodes.length === 0
  useEffect(() => {
    if (!showCanvas || !mapRef.current) return
    const observer = new ResizeObserver(entries => setMapHeight(entries[0].contentRect.height))
    observer.observe(mapRef.current)
    return () => observer.disconnect()
  }, [showCanvas])

  return (
    <div className={s.stage} data-panel={panelOpen || undefined}>
      {stage}

      {showCanvas && (
        <>
          <div className={s.topArea}>
            <div className={s.topLeft}>
              <SearchBox
                nodes={allNodes}
                inputRef={searchRef}
                onPick={n => {
                  pendingFocus.current = n.id
                  select(n.id)
                  if (visible.nodes.some(v => v.id === n.id)) {
                    pendingFocus.current = null
                    canvas.current?.focusNode(n.id)
                  }
                }}
              />
              <p className={s.summary}>
                <b>{summary.concepts}</b> 个知识点 · <b>{summary.relations}</b> 条关系
                {summary.pendingConcepts + summary.pendingRelations > 0 && (
                  <>
                    {' '}
                    · <span className={s.summaryPending}>{summary.pendingConcepts + summary.pendingRelations} 项待确认</span>
                  </>
                )}
                {globalQ.data?.truncated && <span className={s.summaryNote}>只显示连接最多的 {globalQ.data.nodes.length} 个</span>}
              </p>
              <div className={s.focusChips} role="group" aria-label="星图聚光筛选">
                <button
                  type="button"
                  className={s.focusChip}
                  aria-pressed={focusFilter === 'all'}
                  onClick={() => setParam({ focus: null })}
                >
                  全部星图
                </button>
                <button
                  type="button"
                  className={s.focusChip}
                  data-tone="weak"
                  aria-pressed={focusFilter === 'weak'}
                  disabled={weakCount === 0 && focusFilter !== 'weak'}
                  onClick={() => setParam({ focus: focusFilter === 'weak' ? null : 'weak' })}
                >
                  薄弱{weakCount > 0 ? ` ${weakCount}` : ''}
                </button>
                <button
                  type="button"
                  className={s.focusChip}
                  data-tone="pending"
                  aria-pressed={focusFilter === 'pending'}
                  disabled={pendingVisibleCount === 0 && focusFilter !== 'pending'}
                  onClick={() => setParam({ focus: focusFilter === 'pending' ? null : 'pending' })}
                >
                  待确认{pendingVisibleCount > 0 ? ` ${pendingVisibleCount}` : ''}
                </button>
                {pendingVisibleCount > 0 && (
                  <BatchCleanupPopover
                    pendingNodes={visible.nodes.filter(n => n.review_status === 'pending')}
                    materialId={materialId}
                    onDone={() => {
                      void queryClient.invalidateQueries({ queryKey: [GRAPH_QUERY_ROOT] })
                    }}
                  />
                )}
              </div>
            </div>

            <div className={s.topRight}>
              <Segmented
                size="sm"
                ariaLabel="视图"
                value={mode}
                onChange={v => (v !== mode ? toggleLocal() : undefined)}
                options={[
                  { value: 'global', label: '全局' },
                  { value: 'local', label: '局部' },
                ]}
              />
              {mode === 'local' && (
                <Segmented
                  size="sm"
                  ariaLabel="局部图谱的层数"
                  value={String(depth) as '1' | '2' | '3'}
                  onChange={v => setParam({ depth: v })}
                  options={[
                    { value: '1', label: '1 层' },
                    { value: '2', label: '2 层' },
                    { value: '3', label: '3 层' },
                  ]}
                />
              )}
              <Segmented
                size="sm"
                ariaLabel="节点颜色"
                value={prefs.colorMode}
                onChange={v => setPrefs({ ...prefs, colorMode: v })}
                options={[
                  { value: 'mastery', label: '掌握度', icon: <Sparkles /> },
                  { value: 'material', label: '资料', icon: <Palette /> },
                ]}
              />
              <FilterMenu
                prefs={prefs}
                setPrefs={setPrefs}
                materials={globalQ.data?.materials ?? []}
                materialId={materialId}
                setMaterial={id => setParam({ material: id === null ? null : String(id) })}
              />
            </div>

            {isSparse(summary) && !sparseDismissed && !panelOpen && (
              <div className={s.hint} role="status">
                <p>
                  有 <b>{summary.orphans}</b> 个知识点还没和别的连起来。点开一个，给它加上“需要先会”或“相关”，图谱和教练都会更懂你的知识结构。
                </p>
                <IconButton
                  label="知道了"
                  size="sm"
                  onClick={() => {
                    setSparseDismissed(true)
                    writeStored(SPARSE_KEY, '1')
                  }}
                >
                  <X />
                </IconButton>
              </div>
            )}
          </div>

          <div ref={mapRef} className={s.mapArea}>
            <GraphCanvas
              ref={canvas}
              nodes={visible.nodes}
              edges={visible.edges}
              materials={globalQ.data?.materials ?? []}
              colorMode={prefs.colorMode}
              focusFilter={focusFilter}
              slots={slots}
              selectedId={selectedId}
              focusId={focusId}
              insets={insets}
              reducedMotion={reduced}
              busy={busy}
              onSelect={select}
              onEdgeSelect={e => {
                setParam({ concept: String(e.to) })
                setHighlightEdge(e.id)
              }}
              ariaLabel={`知识星图：${visible.nodes.length} 个知识点，${visible.edges.length} 条关系`}
            />
            {filteredEmpty && (
              <div className={s.center}>
                <Empty
                  icon={<SlidersHorizontal />}
                  title="没有符合筛选条件的知识点"
                  actions={
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        setPrefs({ ...prefs, filters: DEFAULT_FILTERS })
                        setParam({ material: null })
                      }}
                    >
                      恢复默认筛选
                    </Button>
                  }
                />
              </div>
            )}

            <Legend colorMode={prefs.colorMode} materials={globalQ.data?.materials ?? []} slots={slots} />

            <div className={s.zoom} role="group" aria-label="视图控制">
              <IconButton label="放大" size="sm" tooltipSide="left" onClick={() => canvas.current?.zoomBy(1.35)}>
                <ZoomIn />
              </IconButton>
              <IconButton label="缩小" size="sm" tooltipSide="left" onClick={() => canvas.current?.zoomBy(1 / 1.35)}>
                <ZoomOut />
              </IconButton>
              <IconButton label="适应窗口" size="sm" tooltipSide="left" onClick={() => canvas.current?.fit()}>
                <Maximize />
              </IconButton>
              <IconButton label="重新布局" size="sm" tooltipSide="left" onClick={() => canvas.current?.relayout()}>
                <Shuffle />
              </IconButton>
            </div>

            {selected && data && (
              <div className={s.panel}>
                <GraphInspector
                  key={selected.id}
                  node={selected}
                  nodes={data.nodes}
                  edges={data.edges}
                  candidates={allNodes}
                  mode={mode}
                  highlightEdgeId={highlightEdge}
                  onSelect={id => select(id)}
                  onClose={() => select(null)}
                  onToggleLocal={toggleLocal}
                />
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
