import { useMemo, useState, type CSSProperties } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Ban, Check, ChevronDown, Focus, GitMerge, Globe2, MessageSquareText, Pencil, Plus, RefreshCw, SlidersHorizontal, Tags, Timer, Trash2, Undo2, X } from 'lucide-react'
import { tr } from '../../i18n'
import { Badge, Button, Confirm, IconButton, MasteryPips, Segmented, Tooltip, toast } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { createConceptEdge, reviewConceptEdge, type EdgeType, type GraphEdge, type GraphNode } from '../../services/graphApi'
import {
  applyConceptOverride,
  clearConceptOverride,
  deleteConcept,
  getConceptDetail,
  getConceptEvidence,
  getConceptState,
  recomputeConceptState,
  reviewConcept,
} from '../../services/learnerModelApi'
import { qk } from '../../app/queryClient'
import { shortDate } from '../../lib/dates'
import { CATEGORY_META, LEVEL_LABEL, evidenceTypeLabel, pct, riskLabel } from '../mastery/masteryModel'
import { IdentityDialog, OverrideDialog } from '../mastery/ConceptDetail'
import { ConceptPicker } from '../knowledgeLab/ConceptPicker'
import {
  RELATION_CHOICES,
  canConfirmEdge,
  coachRoute,
  linkSummary,
  nodeLevel,
  relationRequest,
  relationsOf,
  type Relation,
  type RelationChoice,
} from './graphModel'
import s from './graph.module.css'

/*
 * Right-hand panel for the selected concept: where it stands, what it
 * depends on and unlocks, and the review actions that decide which
 * relations the coach may use.
 */

export const GRAPH_QUERY_ROOT = ['concepts', 'graph'] as const

function sourceOriginLabel(source: string): string | null {
  if (source === 'distillation') return tr('来自蒸馏')
  if (source === 'mindmap') return tr('来自导图')
  if (source === 'manual') return tr('手动添加')
  return null
}

function useGraphInvalidation() {
  const qc = useQueryClient()
  return () => {
    void qc.invalidateQueries({ queryKey: GRAPH_QUERY_ROOT })
    void qc.invalidateQueries({ queryKey: ['learner'] })
    void qc.invalidateQueries({ queryKey: qk.masteryMap })
  }
}

function RelationRow({
  rel,
  byId,
  highlighted,
  showRole,
  onSelect,
}: {
  rel: Relation
  byId: ReadonlyMap<number, GraphNode>
  highlighted: boolean
  showRole: boolean
  onSelect: (id: number) => void
}) {
  const invalidate = useGraphInvalidation()
  const { edge, other } = rel
  const pending = edge.review_status === 'pending'
  const confirmable = canConfirmEdge(edge, byId)

  const review = useMutation({
    mutationFn: (status: 'confirmed' | 'rejected') => reviewConceptEdge(edge.id, status),
    onSuccess: (_r, status) => {
      invalidate()
      if (status === 'confirmed') {
        toast.success('关系已确认，教练之后会用到它')
        return
      }
      toast.info(pending ? '已否决这条关系' : '已移除这条关系', {
        actions: [
          {
            label: '撤销',
            onClick: () => {
              void createConceptEdge({ from_concept_id: edge.from, to_concept_id: edge.to, edge_type: edge.type as EdgeType })
                .then(() => {
                  invalidate()
                  toast.success('已恢复')
                })
                .catch(err => toast.error(getApiErrorMessage(err, '恢复失败')))
            },
          },
        ],
      })
    },
    onError: err => toast.error(getApiErrorMessage(err, '操作失败')),
  })

  return (
    <li className={s.rel} data-pending={pending || undefined} data-highlight={highlighted || undefined}>
      <button type="button" className={s.relName} onClick={() => onSelect(other.id)}>
        <i className={s.relDot} data-hollow={nodeLevel(other) === 0 || undefined} style={{ '--c': `var(--g-m${nodeLevel(other)})` } as CSSProperties} aria-hidden />
        <span>{other.name}</span>
      </button>
      {showRole && <span className={s.relRole}>{rel.role}</span>}
      {pending && <Badge tone="evidence">待确认</Badge>}
      <span className={s.relActions}>
        {pending && (
          <Tooltip label={confirmable ? '确认这条关系' : '先确认两端的知识点'}>
            <span>
              <IconButton
                label="确认这条关系"
                size="sm"
                noTooltip
                disabled={!confirmable || review.isPending}
                onClick={() => review.mutate('confirmed')}
              >
                <Check />
              </IconButton>
            </span>
          </Tooltip>
        )}
        <IconButton
          label={pending ? '否决这条关系' : '移除这条关系'}
          size="sm"
          className={pending ? undefined : s.relRemove}
          disabled={review.isPending}
          onClick={() => review.mutate('rejected')}
        >
          <X />
        </IconButton>
      </span>
    </li>
  )
}

function RelationSection({
  title,
  hint,
  items,
  showRole = false,
  ...rest
}: {
  title: string
  hint?: string
  items: Relation[]
  showRole?: boolean
  byId: ReadonlyMap<number, GraphNode>
  highlightEdgeId: number | null
  onSelect: (id: number) => void
}) {
  if (!items.length) return null
  return (
    <section className={s.relSection}>
      <h3 className={s.relTitle}>
        {title}
        <span>{items.length}</span>
      </h3>
      {hint && <p className={s.relHint}>{hint}</p>}
      <ul className={s.relList}>
        {items.map(r => (
          <RelationRow key={r.edge.id} rel={r} byId={rest.byId} highlighted={r.edge.id === rest.highlightEdgeId} showRole={showRole} onSelect={rest.onSelect} />
        ))}
      </ul>
    </section>
  )
}

function AddRelation({ node, candidates, onDone }: { node: GraphNode; candidates: GraphNode[]; onDone: () => void }) {
  const invalidate = useGraphInvalidation()
  const [choice, setChoice] = useState<RelationChoice>('requires')
  const [target, setTarget] = useState<number | undefined>()
  const options = useMemo(
    () => candidates.filter(c => c.id !== node.id).sort((a, b) => a.name.localeCompare(b.name, 'zh-CN')).map(c => ({ id: c.id, name: c.name })),
    [candidates, node.id],
  )
  const add = useMutation({
    mutationFn: () => createConceptEdge(relationRequest(choice, node.id, target!)),
    onSuccess: r => {
      invalidate()
      toast.success(r.restored ? '已恢复之前否决过的这条关系' : '关系已添加')
      setTarget(undefined)
      onDone()
    },
    onError: err => toast.error(getApiErrorMessage(err, '添加失败')),
  })
  return (
    <div className={s.addForm}>
      <Segmented size="sm" block ariaLabel="关系类型" value={choice} onChange={setChoice} options={RELATION_CHOICES} />
      <ConceptPicker label="另一个知识点" placeholder="选择知识点" options={options} value={target} onChange={setTarget} />
      <div className={s.addFoot}>
        <span className={s.addPreview}>
          {target !== undefined &&
            (choice === 'requires'
              ? `先学「${options.find(o => o.id === target)?.name}」，再学「${node.name}」`
              : choice === 'unlocks'
                ? `先学「${node.name}」，再学「${options.find(o => o.id === target)?.name}」`
                : `「${node.name}」和「${options.find(o => o.id === target)?.name}」相关`)}
        </span>
        <Button size="sm" variant="ghost" onClick={onDone}>
          取消
        </Button>
        <Button size="sm" variant="primary" disabled={target === undefined} loading={add.isPending} onClick={() => add.mutate()}>
          添加
        </Button>
      </div>
    </div>
  )
}

export function GraphInspector({
  node,
  nodes,
  edges,
  candidates,
  mode,
  highlightEdgeId,
  onSelect,
  onClose,
  onToggleLocal,
}: {
  node: GraphNode
  /** everything loaded (unfiltered), so relations hidden by view filters still show here */
  nodes: GraphNode[]
  edges: GraphEdge[]
  /** concepts offered when adding a relation */
  candidates: GraphNode[]
  mode: 'global' | 'local'
  highlightEdgeId: number | null
  onSelect: (id: number) => void
  onClose: () => void
  onToggleLocal: () => void
}) {
  const navigate = useNavigate()
  const invalidate = useGraphInvalidation()
  const [adding, setAdding] = useState(false)
  const [evidenceOpen, setEvidenceOpen] = useState(false)
  const [manageOpen, setManageOpen] = useState(false)
  const [identity, setIdentity] = useState<'rename' | 'alias' | 'merge' | null>(null)
  const [overrideOpen, setOverrideOpen] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [manageBusy, setManageBusy] = useState(false)
  const evidenceQ = useQuery({
    queryKey: ['learner', 'concept-evidence-preview', node.id],
    queryFn: () => getConceptEvidence(node.id, { limit: 6 }),
    enabled: evidenceOpen,
    staleTime: 30_000,
  })
  const stateQ = useQuery({
    queryKey: ['learner', 'state', node.id],
    queryFn: () => getConceptState(node.id),
    enabled: manageOpen || overrideOpen,
    retry: false,
    staleTime: 30_000,
  })
  const detailQ = useQuery({
    queryKey: ['learner', 'concept', node.id],
    queryFn: () => getConceptDetail(node.id),
    enabled: manageOpen,
    retry: false,
    staleTime: 30_000,
  })
  const hasManualOverride = Boolean(stateQ.data?.manual_override?.active || node.mastery_source === 'manual_override')
  const runManageAction = async (fn: () => Promise<unknown>, ok: string, fail: string) => {
    setManageBusy(true)
    try {
      await fn()
      toast.success(ok)
      invalidate()
    } catch (error) {
      toast.error(getApiErrorMessage(error, fail))
    } finally {
      setManageBusy(false)
    }
  }
  const byId = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes])
  const rel = useMemo(() => relationsOf(node.id, nodes, edges), [node.id, nodes, edges])
  const level = nodeLevel(node)
  const risk = riskLabel(node.forgetting_risk)
  const links = linkSummary(node)
  const total = rel.prerequisites.length + rel.unlocks.length + rel.related.length + rel.structure.length

  const reviewNode = useMutation({
    mutationFn: (status: 'confirmed' | 'rejected') => reviewConcept(node.id, status),
    onSuccess: (_r, status) => {
      invalidate()
      if (status === 'rejected') {
        toast.info(`已把「${node.name}」标为不是知识点`)
        onClose()
      } else toast.success('已确认这个知识点')
    },
    onError: err => toast.error(getApiErrorMessage(err, '操作失败')),
  })

  const section = { byId, highlightEdgeId, onSelect }
  const sourceLabel = sourceOriginLabel(node.source)

  return (
    <article className={s.inspector} aria-labelledby="graph-concept-name">
      <header className={s.inspHead}>
        <div className={s.inspEyebrow}>
          知识点
          {node.review_status === 'pending' && <Badge tone="evidence">待确认</Badge>}
          {sourceLabel && <Badge tone="neutral" className={s.sourceTag}>{sourceLabel}</Badge>}
        </div>
        <h2 id="graph-concept-name" className={s.inspName}>
          {node.name}
        </h2>
        <IconButton label="关闭" size="sm" className={s.inspClose} onClick={onClose}>
          <X />
        </IconButton>
      </header>

      <div className={s.inspBody}>
        <div className={s.standing}>
          <MasteryPips level={level} />
          <span className={s.standingText}>
            {level === 0 ? (
              '还没有学习记录'
            ) : (
              <>
                {LEVEL_LABEL[level]} · 掌握 <b>{pct(node.mastery)}</b>
              </>
            )}
          </span>
          {level > 0 && risk.tone !== 'neutral' && <Badge tone={risk.tone}>{risk.text}</Badge>}
        </div>

        {node.review_status === 'confirmed' && (
          <div className={s.confirmedActions}>
            <Button
              size="sm"
              variant="ghost"
              icon={<Ban />}
              className={s.quickAction}
              loading={reviewNode.isPending && reviewNode.variables === 'rejected'}
              disabled={reviewNode.isPending || manageBusy}
              onClick={() => reviewNode.mutate('rejected')}
            >
              不是知识点
            </Button>
            <Button
              size="sm"
              variant="ghost"
              icon={<Trash2 />}
              className={s.quickDelete}
              disabled={reviewNode.isPending || manageBusy}
              onClick={() => setRemoving(true)}
            >
              删除概念
            </Button>
          </div>
        )}

        {node.review_status === 'pending' && (
          <div className={s.pendingCard}>
            <p>这个知识点是从资料里自动抽取的。确认后，它和它的关系才会被教练用来安排学习。</p>
            <div className={s.pendingActions}>
              <Button size="sm" variant="primary" loading={reviewNode.isPending && reviewNode.variables === 'confirmed'} disabled={reviewNode.isPending} onClick={() => reviewNode.mutate('confirmed')}>
                确认
              </Button>
              <Button size="sm" variant="ghost" loading={reviewNode.isPending && reviewNode.variables === 'rejected'} disabled={reviewNode.isPending} onClick={() => reviewNode.mutate('rejected')}>
                不是知识点
              </Button>
            </div>
          </div>
        )}

        {node.description && <p className={s.description}>{node.description}</p>}

        {links.length > 0 && (
          <ul className={s.links} aria-label="挂接的学习内容">
            {links.map(l => (
              <li key={l.key}>
                {l.label}
                <b>{l.count}</b>
              </li>
            ))}
          </ul>
        )}

        <div className={s.relations}>
          <RelationSection title="需要先会" hint="这些没掌握，学它会吃力" items={rel.prerequisites} {...section} />
          <RelationSection title="学完能解锁" items={rel.unlocks} {...section} />
          <RelationSection title="相关" items={rel.related} showRole={rel.related.some(r => r.edge.type !== 'related_to')} {...section} />
          <RelationSection title="组成与例子" items={rel.structure} showRole {...section} />
          {total === 0 && !adding && <p className={s.relEmpty}>还没有和其他知识点连起来。给它加一条前置或相关关系，教练就能把它放进学习路径里。</p>}
        </div>

        {adding ? (
          <AddRelation node={node} candidates={candidates} onDone={() => setAdding(false)} />
        ) : (
          <Button size="sm" variant="soft" icon={<Plus />} className={s.addButton} onClick={() => setAdding(true)}>
            添加关系
          </Button>
        )}

        <details
          className={s.evidenceBox}
          open={evidenceOpen}
          onToggle={e => setEvidenceOpen(e.currentTarget.open)}
        >
          <summary>
            <span>近期学习证据与依据</span>
            <ChevronDown size={14} aria-hidden />
          </summary>
          <div className={s.evidenceContent}>
            {evidenceQ.isLoading ? (
              <p className={s.evidenceHint}>正在读取学习记录…</p>
            ) : evidenceQ.isError ? (
              <p className={s.evidenceHint}>暂时无法读取证据记录。</p>
            ) : (evidenceQ.data?.items ?? []).length === 0 ? (
              <p className={s.evidenceHint}>还没有这个概念的练习或回忆证据，点下方「问教练」或「去专注」开始积累。</p>
            ) : (
              <ul className={s.evidenceList}>
                {(evidenceQ.data?.items ?? []).map(item => (
                  <li key={item.id} className={s.evidenceItem}>
                    <div className={s.evidenceTop}>
                      <strong>{evidenceTypeLabel(item.evidence_type)}</strong>
                      <span>{CATEGORY_META[item.evidence_category]?.label ?? item.evidence_category}</span>
                      <b>{pct(item.score)}</b>
                    </div>
                    <small>
                      {item.observed_at ? shortDate(item.observed_at) : '近期'} · {item.source_type}
                    </small>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </details>

        <details
          className={s.evidenceBox}
          open={manageOpen}
          onToggle={e => setManageOpen(e.currentTarget.open)}
        >
          <summary>
            <span>概念管理</span>
            <ChevronDown size={14} aria-hidden />
          </summary>
          <div className={s.evidenceContent}>
            {detailQ.data && detailQ.data.aliases.length > 0 && (
              <p className={s.evidenceHint} style={{ marginBottom: '0.45rem' }}>
                别名：{detailQ.data.aliases.map(a => a.alias).join('、')}
              </p>
            )}
            {hasManualOverride && (
              <p className={s.evidenceHint} style={{ marginBottom: '0.45rem' }}>
                当前为手动修正的掌握度{stateQ.data?.manual_override?.reason ? `（${stateQ.data.manual_override.reason}）` : ''}。
              </p>
            )}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.375rem' }}>
              <Button size="sm" variant="secondary" icon={<Pencil />} disabled={manageBusy} onClick={() => setIdentity('rename')}>
                改名
              </Button>
              <Button size="sm" variant="secondary" icon={<Tags />} disabled={manageBusy} onClick={() => setIdentity('alias')}>
                添加别名
              </Button>
              <Button size="sm" variant="secondary" icon={<GitMerge />} disabled={manageBusy} onClick={() => setIdentity('merge')}>
                合并重复概念
              </Button>
              <Button size="sm" variant="secondary" icon={<SlidersHorizontal />} disabled={manageBusy} onClick={() => setOverrideOpen(true)}>
                手动修正掌握度
              </Button>
              <Button
                size="sm"
                variant="ghost"
                icon={<RefreshCw />}
                loading={manageBusy}
                onClick={() => void runManageAction(() => recomputeConceptState(node.id), '已重新计算', '重新计算失败')}
              >
                重新计算
              </Button>
              {hasManualOverride && (
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Undo2 />}
                  disabled={manageBusy}
                  onClick={() => void runManageAction(() => clearConceptOverride(node.id, '在知识星图撤销手动修正'), '已恢复根据学习记录估计', '撤销失败')}
                >
                  恢复自动估计
                </Button>
              )}
              {node.review_status !== 'confirmed' && (
                <Button size="sm" variant="danger" icon={<Trash2 />} disabled={manageBusy} onClick={() => setRemoving(true)}>
                  删除概念
                </Button>
              )}
            </div>
          </div>
        </details>
      </div>

      <footer className={s.inspFoot}>
        <Button size="sm" variant="secondary" icon={mode === 'local' ? <Globe2 /> : <Focus />} onClick={onToggleLocal}>
          {mode === 'local' ? '回到全局' : '局部图谱'}
        </Button>
        <Button size="sm" variant="secondary" icon={<MessageSquareText />} onClick={() => navigate(coachRoute(node, rel))}>
          问教练
        </Button>
        <Button
          size="sm"
          variant="primary"
          icon={<Timer />}
          onClick={() => navigate(`/pomodoro?focus_title=${encodeURIComponent(node.name)}&quick=25`)}
        >
          去专注
        </Button>
      </footer>

      <OverrideDialog
        open={overrideOpen}
        onOpenChange={setOverrideOpen}
        name={node.name}
        state={stateQ.data}
        initialMastery={node.mastery}
        onApply={async body => {
          await applyConceptOverride(node.id, body)
          toast.success('已按你的判断修正', { description: '学习记录仍然保留，随时可以恢复自动估计。' })
          invalidate()
        }}
      />
      <IdentityDialog
        mode={identity}
        onOpenChange={v => !v && setIdentity(null)}
        concept={node}
        concepts={candidates.length > 0 ? candidates : nodes}
        onDone={invalidate}
      />
      <Confirm
        open={removing}
        onOpenChange={setRemoving}
        tone="danger"
        title={`删除概念「${node.name}」？`}
        description="它的关系、别名和学习状态都会清除（保留删除记录）。如果只是名字不对，可以改名或并入另一个概念。"
        confirmLabel="删除概念"
        onConfirm={async () => {
          try {
            await deleteConcept(node.id)
            toast.success('概念已删除')
            onClose()
            invalidate()
          } catch (error) {
            toast.error(getApiErrorMessage(error, '删除失败'))
            throw error
          }
        }}
      />
    </article>
  )
}
