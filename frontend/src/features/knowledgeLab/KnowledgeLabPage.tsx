import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  Ban,
  Check,
  ChevronDown,
  FileText,
  FlaskConical,
  Network,
  RefreshCw,
  Route,
  Search,
  Sparkles,
  Upload,
  Workflow,
} from 'lucide-react'
import {
  Badge,
  Button,
  Checkbox,
  Empty,
  Input,
  Notice,
  Page,
  PageHeader,
  Segmented,
  Skeleton,
  Spinner,
  Stat,
  StatGrid,
  Textarea,
  toast,
} from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { rebuildKnowledgeProjection } from '../../services/knowledgeApi'
import {
  getExtractionRun,
  getKnowledgeLabStatus,
  getMaterialClaims,
  getMaterialExtraction,
  listLabConcepts,
  listLabMaterials,
  reviewLabClaim,
  runLabAssociation,
  runLabKnowledgePath,
  startMaterialExtraction,
  uploadLabMaterial,
  type AssociationItem,
  type AssociationResponse,
  type ExtractionRun,
  type KnowledgeLabMaterial,
  type KnowledgePathResponse,
  type LabClaim,
} from '../../services/knowledgeLabApi'
import { usePageChrome } from '../../app/shell/shellStore'
import { ConceptMultiPicker, ConceptPicker } from './ConceptPicker'
import { ResolutionDrawer } from './ResolutionDrawer'
import { filterByName, isRunning, learningStatus, readinessOf, score, statusMeta, type ClaimFilter, type Readiness } from './labModel'
import s from './lab.module.css'

const labKey = {
  global: ['knowledge-lab', 'global'] as const,
  status: ['knowledge-lab', 'global', 'status'] as const,
  materials: ['knowledge-lab', 'global', 'materials'] as const,
  concepts: ['knowledge-lab', 'global', 'concepts'] as const,
  material: (id?: number) => ['knowledge-lab', 'material', id] as const,
}

const ACCEPT = '.md,.markdown,.txt,.html,.htm,.pdf,.docx,.pptx,.epub,.csv,.json'

export function KnowledgeLabPage() {
  const qc = useQueryClient()
  const [selectedId, setSelectedId] = useState<number>()
  const [filter, setFilter] = useState<ClaimFilter>('all')
  const [polled, setPolled] = useState<Record<number, ExtractionRun>>({})
  const [resolutionOpen, setResolutionOpen] = useState(false)
  const [projectionBusy, setProjectionBusy] = useState(false)

  usePageChrome({ title: 'Knowledge Lab' })

  const status = useQuery({ queryKey: labKey.status, queryFn: getKnowledgeLabStatus })
  const materials = useQuery({ queryKey: labKey.materials, queryFn: listLabMaterials })
  const concepts = useQuery({ queryKey: labKey.concepts, queryFn: listLabConcepts })

  const materialList = useMemo(() => materials.data ?? [], [materials.data])
  const materialId = selectedId ?? materialList[0]?.id
  const material = materialList.find(m => m.id === materialId) ?? null

  const extraction = useQuery({
    queryKey: [...labKey.material(materialId), 'extraction'],
    queryFn: () => getMaterialExtraction(materialId!),
    enabled: materialId != null,
  })
  const claims = useQuery({
    queryKey: [...labKey.material(materialId), 'claims', filter],
    queryFn: () => getMaterialClaims(materialId!, filter),
    enabled: materialId != null,
  })

  const refreshGlobal = useCallback(() => qc.invalidateQueries({ queryKey: labKey.global }), [qc])
  const refreshMaterial = useCallback((id: number) => qc.invalidateQueries({ queryKey: labKey.material(id) }), [qc])

  // The freshest run for this material: a polled run while it is running (or
  // once it matches the server's latest), otherwise the server's latest run.
  const latestRun = extraction.data?.runs?.[0] ?? null
  const polledRun = materialId != null ? polled[materialId] : undefined
  const run = polledRun && (isRunning(polledRun) || !latestRun || polledRun.id === latestRun.id) ? polledRun : latestRun
  const runId = run?.id
  const running = isRunning(run)

  useEffect(() => {
    if (materialId == null || runId == null || !running) return
    const timer = window.setInterval(() => {
      void getExtractionRun(runId)
        .then(next => {
          setPolled(p => ({ ...p, [materialId]: next }))
          if (!isRunning(next)) {
            void refreshMaterial(materialId)
            void refreshGlobal()
          }
        })
        .catch(() => undefined)
    }, 1500)
    return () => window.clearInterval(timer)
  }, [materialId, runId, running, refreshGlobal, refreshMaterial])

  const [extracting, setExtracting] = useState(false)
  const extract = async () => {
    if (materialId == null) return
    setExtracting(true)
    try {
      const next = await startMaterialExtraction(materialId)
      setPolled(p => ({ ...p, [materialId]: next }))
      toast.success(`已创建 ${next.extractor_type} 抽取任务`)
      void refreshMaterial(materialId)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '抽取任务创建失败'))
    } finally {
      setExtracting(false)
    }
  }

  const rebuildProjection = async () => {
    setProjectionBusy(true)
    try {
      await rebuildKnowledgeProjection(true)
      toast.success('已重新排队知识投影', { description: '完成后刷新运行状态即可看到结果。' })
      window.setTimeout(() => void refreshGlobal(), 1200)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '投影重建排队失败'))
    } finally {
      setProjectionBusy(false)
    }
  }

  const ready = readinessOf(status.data)
  const booting = status.isLoading || materials.isLoading
  const confirmedConcepts = useMemo(() => (concepts.data ?? []).filter(c => c.review_status === 'confirmed'), [concepts.data])
  const pendingResolution = extraction.data?.pending_resolution_count ?? 0

  return (
    <Page width="wide">
      <PageHeader
        kicker={
          <>
            <FlaskConical aria-hidden />
            实验台 · Dogfooding
          </>
        }
        title="Knowledge Lab"
        lead="从资料导入一路检查到 Claim、概念、先修路径和联想。这里用的是你的真实数据，不是独立的演示库。"
        actions={
          <>
            <Button variant="ghost" icon={<RefreshCw />} loading={status.isFetching && !status.isLoading} onClick={() => void refreshGlobal()}>
              刷新状态
            </Button>
            <Button icon={<Workflow />} loading={projectionBusy} onClick={() => void rebuildProjection()}>
              重建投影
            </Button>
          </>
        }
      />

      {status.isError ? (
        <Notice
          tone="danger"
          title="Knowledge Lab 初始化失败"
          className={s.block}
          actions={
            <Button size="sm" onClick={() => void refreshGlobal()}>
              重试
            </Button>
          }
        >
          {getApiErrorMessage(status.error, '请检查后端是否启动')}
        </Notice>
      ) : (
        !booting &&
        !ready.enabled && (
          <Notice tone="warning" title="Knowledge V2 当前未启用" className={s.block}>
            需要在服务端开启 <code>KNOWLEDGE_V2_ENABLED</code>；联想和先修路径还需要各自的功能开关。
          </Notice>
        )
      )}

      <RuntimePanel loading={status.isLoading} counts={status.data?.counts} ready={ready} />

      <section className={s.workbench} aria-label="资料与 Claim 审核">
        <SourcesPane
          materials={materialList}
          loading={materials.isLoading}
          selectedId={materialId}
          onSelect={id => setSelectedId(id)}
          onUploaded={id => {
            void refreshGlobal()
            setSelectedId(id)
          }}
        />

        <div className={s.reviewPane}>
          <div className={s.extractBar}>
            <div className={s.extractInfo}>
              <span className={s.stepTitle}>{material ? material.title : '先选择一份资料'}</span>
              {material && (
                <span className={s.extractMeta}>
                  <Badge tone={statusMeta(run?.status ?? extraction.data?.status ?? 'not_started').tone}>
                    {running && <Spinner size={11} />}
                    {statusMeta(run?.status ?? extraction.data?.status ?? 'not_started').label}
                  </Badge>
                  <span>抽取器 {run?.extractor_type ?? '—'}</span>
                  <span>待审核 Claim {extraction.data?.pending_claim_count ?? claims.data?.counts.pending ?? 0}</span>
                  <span>待解析 {pendingResolution}</span>
                </span>
              )}
              {run?.last_error && !running && <span className={s.runError}>{run.last_error}</span>}
            </div>
            <div className={s.extractActions}>
              <Button
                size="sm"
                variant="ghost"
                icon={<RefreshCw />}
                disabled={materialId == null}
                loading={(extraction.isFetching || claims.isFetching) && !extraction.isLoading}
                onClick={() => materialId != null && void refreshMaterial(materialId)}
              >
                刷新
              </Button>
              <Button size="sm" variant="primary" icon={<Sparkles />} loading={extracting} disabled={materialId == null || !ready.enabled || running} onClick={() => void extract()}>
                {latestRun ? '重新抽取' : '开始抽取'}
              </Button>
            </div>
          </div>

          <div className={s.claimsHead}>
            <h2 className={s.stepTitle}>
              <span className={s.stepNo}>2</span>Claim 与证据
            </h2>
            <div className={s.claimFilters}>
              <Segmented
                size="sm"
                ariaLabel="按审核状态筛选"
                value={filter}
                onChange={setFilter}
                options={[
                  { value: 'all', label: `全部${claims.data ? ` ${claims.data.counts.total}` : ''}` },
                  { value: 'pending', label: `待审核${claims.data ? ` ${claims.data.counts.pending}` : ''}` },
                  { value: 'confirmed', label: `已确认${claims.data ? ` ${claims.data.counts.confirmed}` : ''}` },
                  { value: 'rejected', label: `已拒绝${claims.data ? ` ${claims.data.counts.rejected}` : ''}` },
                ]}
              />
            </div>
            <Button size="sm" icon={<Network />} disabled={materialId == null} onClick={() => setResolutionOpen(true)}>
              概念解析{pendingResolution > 0 && <span className={s.count}>{pendingResolution}</span>}
            </Button>
          </div>

          <ClaimList
            loading={claims.isLoading || (materialId == null && booting)}
            hasMaterial={materialId != null}
            error={claims.isError ? getApiErrorMessage(claims.error, '资料知识状态加载失败') : null}
            onRetry={() => void claims.refetch()}
            claims={claims.data?.claims ?? []}
            truncated={Boolean(claims.data?.truncated)}
            onReviewed={() => {
              if (materialId != null) void refreshMaterial(materialId)
              void refreshGlobal()
            }}
          />
        </div>
      </section>

      <PathSection concepts={confirmedConcepts} />
      <AssociationSection material={material} />

      <ResolutionDrawer
        open={resolutionOpen}
        onOpenChange={setResolutionOpen}
        materialId={materialId}
        materialTitle={material?.title}
        onResolved={async () => {
          if (materialId != null) await refreshMaterial(materialId)
          await refreshGlobal()
        }}
      />
    </Page>
  )
}

/* ---------------- Runtime / readiness ---------------- */

function RuntimePanel({ loading, counts, ready }: { loading: boolean; counts?: { sources: number; claims: number; confirmed_claim_links: number; pending_resolution: number }; ready: Readiness }) {
  const flags: Array<{ label: string; value: string; on: boolean }> = [
    { label: 'Knowledge V2', value: ready.enabled ? '开启' : '关闭', on: ready.enabled },
    { label: '图后端', value: ready.backend, on: ready.backend === 'neo4j' },
    { label: '主库就绪', value: ready.primaryReady ? '是' : '否', on: ready.primaryReady },
    { label: '服务就绪', value: ready.servingReady ? '是' : '否', on: ready.servingReady },
    { label: '投影已追平', value: ready.caughtUp ? '是' : '否 / 不适用', on: ready.caughtUp },
  ]
  return (
    <section className={s.runtime} aria-label="运行状态">
      {loading ? (
        <Skeleton height={64} radius={8} />
      ) : (
        <StatGrid cols={4} className={s.runtimeStats}>
          <Stat label="来源" value={counts?.sources ?? 0} />
          <Stat label="Claim" value={counts?.claims ?? 0} />
          <Stat label="已确认关联" value={counts?.confirmed_claim_links ?? 0} />
          <Stat label="待解析" value={counts?.pending_resolution ?? 0} />
        </StatGrid>
      )}
      <ul className={s.flags}>
        {flags.map(f => (
          <li key={f.label} data-on={f.on || undefined}>
            <i aria-hidden />
            <span>{f.label}</span>
            <b>{loading ? '…' : f.value}</b>
          </li>
        ))}
      </ul>
      {!loading && ready.backend !== 'neo4j' && (
        <p className={s.runtimeHint}>联想可以继续使用 SQL；先修路径依赖图后端，云端测试时建议启用可选的 Neo4j。</p>
      )}
    </section>
  )
}

/* ---------------- 1 · Sources ---------------- */

function SourcesPane({
  materials,
  loading,
  selectedId,
  onSelect,
  onUploaded,
}: {
  materials: KnowledgeLabMaterial[]
  loading: boolean
  selectedId?: number
  onSelect: (id: number) => void
  onUploaded: (id: number) => void
}) {
  const [query, setQuery] = useState('')
  const [uploading, setUploading] = useState(false)
  const [dragging, setDragging] = useState(false)
  const fileRef = useRef<HTMLInputElement | null>(null)
  const shown = useMemo(() => filterByName(materials.map(m => ({ ...m, name: m.title })), query, 100), [materials, query])

  const upload = async (file?: File) => {
    if (!file) return
    setUploading(true)
    try {
      const uploaded = await uploadLabMaterial(file)
      toast.success(uploaded.duplicate ? '资料已存在，已复用现有记录' : '资料上传成功')
      onUploaded(uploaded.id)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '资料上传失败'))
    } finally {
      setUploading(false)
    }
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setDragging(false)
    void upload(e.dataTransfer.files?.[0])
  }

  return (
    <aside className={s.sourcesPane} aria-labelledby="lab-sources">
      <h2 id="lab-sources" className={s.stepTitle}>
        <span className={s.stepNo}>1</span>导入与抽取
      </h2>
      <input
        ref={fileRef}
        type="file"
        accept={ACCEPT}
        hidden
        onChange={e => {
          void upload(e.target.files?.[0])
          e.target.value = ''
        }}
      />
      <button
        type="button"
        className={s.dropzone}
        data-dragging={dragging || undefined}
        disabled={uploading}
        onClick={() => fileRef.current?.click()}
        onDragOver={e => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        {uploading ? <Spinner size={18} /> : <Upload aria-hidden />}
        <span className={s.dropTitle}>{uploading ? '正在上传…' : '拖入或选择技术笔记'}</span>
        <span className={s.dropHint}>Markdown / TXT / PDF / DOCX</span>
      </button>

      <Input size="sm" prefix={<Search />} placeholder="搜索资料" aria-label="搜索资料" value={query} onChange={e => setQuery(e.target.value)} />
      <div className={s.materialList} role="list">
        {loading ? (
          [0, 1, 2, 3].map(i => <Skeleton key={i} height={40} radius={8} />)
        ) : shown.length === 0 ? (
          <p className={s.muted}>{materials.length === 0 ? '还没有资料，先上传一份。' : '没有匹配的资料'}</p>
        ) : (
          shown.map(m => {
            const ex = (m.knowledge_extraction ?? null) as { status?: string; pending_claim_count?: number } | null
            return (
              <button key={m.id} type="button" role="listitem" className={s.material} aria-current={m.id === selectedId || undefined} onClick={() => onSelect(m.id)}>
                <FileText aria-hidden />
                <span className={s.materialText}>
                  <span className={s.materialTitle}>{m.title}</span>
                  <span className={s.materialMeta}>
                    {m.file_type ? m.file_type.toUpperCase() : '资料'}
                    {ex?.status && ` · ${statusMeta(ex.status).label}`}
                    {ex?.pending_claim_count ? ` · 待审 ${ex.pending_claim_count}` : ''}
                  </span>
                </span>
              </button>
            )
          })
        )}
      </div>
    </aside>
  )
}

/* ---------------- 2 · Claims ---------------- */

function ClaimList({
  loading,
  hasMaterial,
  error,
  onRetry,
  claims,
  truncated,
  onReviewed,
}: {
  loading: boolean
  hasMaterial: boolean
  error: string | null
  onRetry: () => void
  claims: LabClaim[]
  truncated: boolean
  onReviewed: () => void
}) {
  const [busy, setBusy] = useState<number | null>(null)

  const review = async (claim: LabClaim, next: 'confirmed' | 'rejected') => {
    setBusy(claim.id)
    try {
      await reviewLabClaim(claim.id, next)
      toast.success(next === 'confirmed' ? 'Claim 已确认' : 'Claim 已拒绝')
      onReviewed()
    } catch (e) {
      toast.error(getApiErrorMessage(e, 'Claim 审核失败'))
    } finally {
      setBusy(null)
    }
  }

  if (error) {
    return (
      <Notice
        tone="danger"
        title="Claim 没能加载"
        actions={
          <Button size="sm" onClick={onRetry}>
            重试
          </Button>
        }
      >
        {error}
      </Notice>
    )
  }
  if (loading) {
    return (
      <div className={s.stack}>
        {[0, 1, 2].map(i => (
          <Skeleton key={i} height={96} radius={10} />
        ))}
      </div>
    )
  }
  if (claims.length === 0) {
    return (
      <Empty
        icon={<FileText />}
        title={hasMaterial ? '这份资料还没有可展示的 Claim' : '先选择资料'}
        body={hasMaterial ? '开始抽取后，从原文中找到依据的 Claim 会出现在这里等你审核。' : '从左侧选择或上传一份资料。'}
      />
    )
  }
  return (
    <>
      {truncated && <p className={s.muted}>列表已截断，只显示前 300 条。</p>}
      <ul className={s.claims}>
        {claims.map(c => {
          const st = statusMeta(c.review_status)
          const noEvidence = c.evidence.length === 0
          return (
            <li key={c.id} className={s.claim} data-status={c.review_status}>
              <div className={s.claimHead}>
                <Badge tone={st.tone}>{st.label}</Badge>
                <Badge variant="outline">{c.claim_kind}</Badge>
                <span className={s.claimMeta}>
                  置信度 {score(c.confidence)} · {c.derivation_type}
                </span>
              </div>
              <p className={s.statement}>{c.statement}</p>
              {c.concepts.length > 0 && (
                <div className={s.conceptTags}>
                  {c.concepts.map(k => (
                    <span key={k.link_id} className={s.conceptTag} data-confirmed={k.review_status === 'confirmed' || undefined}>
                      {k.name}
                      <i>{k.relation_type}</i>
                    </span>
                  ))}
                </div>
              )}
              {c.evidence.map(e => (
                <blockquote key={e.id} className={s.evidence}>
                  {e.excerpt}
                  <footer>
                    证据 · {e.grounding_method} · {score(e.confidence)}
                  </footer>
                </blockquote>
              ))}
              {noEvidence && <p className={s.warn}>没有证据，不能确认这个 Claim。</p>}
              {c.review_status === 'pending' && (
                <div className={s.claimActions}>
                  <Button size="sm" variant="primary" icon={<Check />} loading={busy === c.id} disabled={noEvidence || (busy !== null && busy !== c.id)} onClick={() => void review(c, 'confirmed')}>
                    确认
                  </Button>
                  <Button size="sm" variant="danger" icon={<Ban />} disabled={busy !== null} onClick={() => void review(c, 'rejected')}>
                    拒绝
                  </Button>
                </div>
              )}
            </li>
          )
        })}
      </ul>
    </>
  )
}

/* ---------------- 3 · Knowledge path ---------------- */

function PathSection({ concepts }: { concepts: Array<{ id: number; name: string; mastery: number }> }) {
  const [starts, setStarts] = useState<number[]>([])
  const [target, setTarget] = useState<number>()
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<KnowledgePathResponse | null>(null)

  const run = async () => {
    if (!starts.length || !target) {
      toast.warning('请选择至少一个起点概念和一个目标概念')
      return
    }
    setLoading(true)
    setResult(null)
    try {
      setResult(await runLabKnowledgePath({ start_concept_ids: starts, target_concept_id: target, max_depth: 6, relation_types: ['prerequisite_of'], limit: 3 }))
    } catch (e) {
      toast.error(getApiErrorMessage(e, '先修路径查询失败'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className={s.panel} aria-labelledby="lab-path">
      <div className={s.panelHead}>
        <h2 id="lab-path" className={s.stepTitle}>
          <span className={s.stepNo}>3</span>概念与先修路径
        </h2>
        <span className={s.panelMeta}>已确认 {concepts.length} 个概念</span>
      </div>
      <p className={s.panelLead}>先完成 Claim 审核和概念解析，再用已确认的概念测试先修路径。</p>
      {concepts.length > 0 && (
        <div className={s.inventory}>
          {concepts.slice(0, 16).map(c => (
            <span key={c.id} className={s.conceptTag} data-confirmed>
              {c.name}
              <i>{Math.round(c.mastery)}</i>
            </span>
          ))}
          {concepts.length > 16 && <span className={s.muted}>等 {concepts.length} 个</span>}
        </div>
      )}
      <div className={s.pathForm}>
        <div className={s.formCol}>
          <span className={s.formLabel}>起点（你已掌握或想从这里开始）</span>
          <ConceptMultiPicker options={concepts} value={starts} onChange={setStarts} label="起点概念" placeholder="选择起点" />
        </div>
        <ArrowRight className={s.formArrow} aria-hidden />
        <div className={s.formCol}>
          <span className={s.formLabel}>目标</span>
          <ConceptPicker options={concepts} value={target} onChange={setTarget} label="目标概念" placeholder="选择目标" />
        </div>
        <Button variant="primary" icon={<Route />} loading={loading} onClick={() => void run()}>
          查询路径
        </Button>
      </div>

      {result?.status === 'no_path' && (
        <Notice tone="ink" className={s.block}>
          没有找到满足当前关系和深度限制的路径。
        </Notice>
      )}
      {result && result.paths.length > 0 && (
        <ol className={s.paths}>
          {result.paths.map((p, i) => (
            <li key={i} className={s.pathCard}>
              <div className={s.pathHead}>
                <b>路径 {i + 1}</b>
                <span className={s.claimMeta}>
                  深度 {p.depth} · 评分 {score(p.score)}
                </span>
              </div>
              <div className={s.chain}>
                {p.nodes.map((n, j) => {
                  const ls = learningStatus(n.learning_status)
                  return (
                    <span key={`${n.concept_id}-${j}`} className={s.chainStep}>
                      <span className={s.node} data-role={n.is_target ? 'target' : n.is_start ? 'start' : undefined}>
                        {n.name}
                        <Badge tone={ls.tone}>{ls.label}</Badge>
                      </span>
                      {j < p.edges.length && <span className={s.edge}>{p.edges[j].relation_type}</span>}
                    </span>
                  )
                })}
              </div>
              {p.edges.map((e, j) => (
                <details key={j} className={s.disclosure}>
                  <summary>
                    <ChevronDown aria-hidden />
                    {e.from.name} → {e.relation_type} → {e.to.name}
                    <span className={s.claimMeta}> · {e.provenance_status}</span>
                  </summary>
                  {e.evidence.length ? (
                    e.evidence.map((ev, k) => (
                      <blockquote key={k} className={s.evidence}>
                        {ev.excerpt}
                      </blockquote>
                    ))
                  ) : (
                    <p className={s.muted}>没有可展示的来源摘录；来源状态已显式标记。</p>
                  )}
                </details>
              ))}
            </li>
          ))}
        </ol>
      )}
      {result && <Diagnostics title="路径运行诊断" data={result.runtime} />}
    </section>
  )
}

/* ---------------- 4 · Association ---------------- */

function AssociationSection({ material }: { material: KnowledgeLabMaterial | null }) {
  const [text, setText] = useState('')
  const [anchored, setAnchored] = useState(true)
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<AssociationResponse | null>(null)

  // Results were anchored to the previous material; the question text stays.
  const materialId = material?.id
  useEffect(() => setResult(null), [materialId])

  const run = async () => {
    const q = text.trim()
    if (!q) {
      toast.warning('先输入一个想测试的联想问题或文本')
      return
    }
    setLoading(true)
    setResult(null)
    try {
      const useMaterial = anchored && material != null
      setResult(await runLabAssociation({ text: q, source_type: useMaterial ? 'material' : undefined, source_id: useMaterial ? material.id : undefined, limit: 5 }))
    } catch (e) {
      toast.error(getApiErrorMessage(e, '联想查询失败'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className={s.panel} aria-labelledby="lab-assoc">
      <div className={s.panelHead}>
        <h2 id="lab-assoc" className={s.stepTitle}>
          <span className={s.stepNo}>4</span>联想 · 可解释的多跳关联
        </h2>
        <span className={s.panelMeta}>Association V2</span>
      </div>
      <Textarea
        autoGrow
        rows={3}
        maxHeight={220}
        value={text}
        onChange={e => setText(e.target.value)}
        placeholder="例如：Tool Calling 和 Agent Runtime 为什么有关？也可以粘贴一段想寻找关联的知识。"
        aria-label="联想文本"
      />
      <div className={s.assocBar}>
        <Checkbox
          checked={anchored && material != null}
          disabled={material == null}
          onCheckedChange={setAnchored}
          label={material ? `以《${material.title}》为锚点（不把同一资料的 Claim 当成跨来源推荐）` : '以当前资料为锚点'}
        />
        <Button variant="primary" icon={<Sparkles />} loading={loading} onClick={() => void run()}>
          运行联想
        </Button>
      </div>

      {result && result.associations.length === 0 && (
        <Notice tone="ink" className={s.block}>
          当前没有找到满足证据和来源约束的关联。
        </Notice>
      )}
      {result && result.associations.length > 0 && (
        <ul className={s.assocList}>
          {result.associations.map(a => (
            <AssociationCard key={a.related.claim_id} item={a} />
          ))}
        </ul>
      )}
      {result && <Diagnostics title="联想诊断" data={result.diagnostics} />}
    </section>
  )
}

function AssociationCard({ item }: { item: AssociationItem }) {
  return (
    <li className={s.assoc}>
      <div className={s.claimHead}>
        <Badge tone="ink">{item.relation}</Badge>
        {item.inferred && <Badge tone="evidence">推断关联</Badge>}
        <span className={s.claimMeta}>
          评分 {score(item.score)} · 置信度 {score(item.confidence)}
        </span>
      </div>
      <p className={s.statement}>{item.related.claim}</p>
      <p className={s.claimMeta}>来源：{item.related.source_title || `${item.related.source_type}:${item.related.source_id}`}</p>
      {item.shared_structure && <p className={s.assocLine}>共同结构：{item.shared_structure}</p>}
      {item.important_difference && <p className={s.assocLine}>关键差异：{item.important_difference}</p>}
      {item.evidence.related.slice(0, 2).map(e => (
        <blockquote key={e.evidence_key} className={s.evidence}>
          {e.excerpt}
        </blockquote>
      ))}
      {item.explanation && (
        <div className={s.explain}>
          <span className={s.formLabel}>多跳解释</span>
          <p>{item.explanation.summary}</p>
          <div className={s.chain}>
            {item.explanation.steps.map((step, i) => (
              <span key={i} className={step.type === 'relation' ? s.edge : s.node}>
                {String(step.type === 'concept' ? step.name : step.type === 'relation' ? step.relation_type : step.label || step.type)}
              </span>
            ))}
          </div>
        </div>
      )}
    </li>
  )
}

function Diagnostics({ title, data }: { title: string; data: unknown }) {
  return (
    <details className={s.disclosure}>
      <summary>
        <ChevronDown aria-hidden />
        {title}
      </summary>
      <pre className={s.pre}>{JSON.stringify(data, null, 2)}</pre>
    </details>
  )
}
