import { useMemo, useState, type CSSProperties } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Check, Focus, Globe2, MessageSquareText, Plus, X } from 'lucide-react'
import { Badge, Button, IconButton, MasteryPips, Segmented, Tooltip, toast } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { createConceptEdge, reviewConceptEdge, type EdgeType, type GraphEdge, type GraphNode } from '../../services/graphApi'
import { reviewConcept } from '../../services/learnerModelApi'
import { qk } from '../../app/queryClient'
import { LEVEL_LABEL, pct, riskLabel } from '../mastery/masteryModel'
import { ConceptPicker } from '../knowledgeLab/ConceptPicker'
import {
  RELATION_CHOICES,
  canConfirmEdge,
  coachRoute,
  evidenceRoute,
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

function useGraphInvalidation() {
  const qc = useQueryClient()
  return () => {
    void qc.invalidateQueries({ queryKey: GRAPH_QUERY_ROOT })
    void qc.invalidateQueries({ queryKey: ['learner', 'concepts'] })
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

  return (
    <article className={s.inspector} aria-labelledby="graph-concept-name">
      <header className={s.inspHead}>
        <div className={s.inspEyebrow}>
          知识点
          {node.review_status === 'pending' && <Badge tone="evidence">待确认</Badge>}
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

        {node.review_status === 'pending' && (
          <div className={s.pendingCard}>
            <p>这个知识点是从资料里自动抽取的。确认后，它和它的关系才会被教练用来安排学习。</p>
            <div className={s.pendingActions}>
              <Button size="sm" variant="primary" loading={reviewNode.isPending && reviewNode.variables === 'confirmed'} disabled={reviewNode.isPending} onClick={() => reviewNode.mutate('confirmed')}>
                确认
              </Button>
              <Button size="sm" variant="ghost" disabled={reviewNode.isPending} onClick={() => reviewNode.mutate('rejected')}>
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
          {total === 0 && !adding && <p className={s.relEmpty}>还没有和其他知识点连起来。给它加一条先修或相关关系，教练就能把它放进学习路径里。</p>}
        </div>

        {adding ? (
          <AddRelation node={node} candidates={candidates} onDone={() => setAdding(false)} />
        ) : (
          <Button size="sm" variant="soft" icon={<Plus />} className={s.addButton} onClick={() => setAdding(true)}>
            添加关系
          </Button>
        )}
      </div>

      <footer className={s.inspFoot}>
        <Button size="sm" variant="secondary" icon={mode === 'local' ? <Globe2 /> : <Focus />} onClick={onToggleLocal}>
          {mode === 'local' ? '回到全局' : '局部图谱'}
        </Button>
        <Button size="sm" variant="secondary" icon={<MessageSquareText />} onClick={() => navigate(coachRoute(node, rel))}>
          问教练
        </Button>
        <Button size="sm" variant="ghost" iconRight={<ArrowUpRight />} onClick={() => navigate(evidenceRoute(node.id))}>
          看依据
        </Button>
      </footer>
    </article>
  )
}

