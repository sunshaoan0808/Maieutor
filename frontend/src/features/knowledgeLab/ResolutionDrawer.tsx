import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Ban, Check, GitMerge, Plus, Tags } from 'lucide-react'
import { Badge, Button, Drawer, Empty, LinkButton, Notice, Skeleton, toast } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { listResolutionCandidates, resolveKnowledgeCandidate, type ResolutionAction, type ResolutionCandidate } from '../../services/knowledgeApi'
import { listLearnerConcepts, type ConceptSummary } from '../../services/learnerModelApi'
import { ConceptPicker } from './ConceptPicker'
import { RELATION_LABEL } from './labModel'
import s from './lab.module.css'

/*
 * Concept resolution queue for one material: each extracted mention is linked
 * to an existing concept, added as an alias, created as a new concept or
 * ignored. Semantic matches are only suggestions; nothing merges until chosen.
 */

export function ResolutionDrawer({
  open,
  materialId,
  materialTitle,
  onOpenChange,
  onResolved,
}: {
  open: boolean
  materialId?: number
  materialTitle?: string
  onOpenChange: (v: boolean) => void
  onResolved: () => void | Promise<void>
}) {
  const navigate = useNavigate()
  const [candidates, setCandidates] = useState<ResolutionCandidate[]>([])
  const [concepts, setConcepts] = useState<ConceptSummary[]>([])
  const [picked, setPicked] = useState<Record<number, number | undefined>>({})
  const [loading, setLoading] = useState(false)
  const [busyId, setBusyId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!open) return
    setLoading(true)
    setError(null)
    try {
      const [nextCandidates, nextConcepts] = await Promise.all([
        listResolutionCandidates({ sourceType: materialId ? 'material' : undefined, sourceId: materialId, limit: 100 }),
        listLearnerConcepts(500),
      ])
      setCandidates(nextCandidates)
      setConcepts(nextConcepts.filter(c => c.review_status === 'confirmed'))
      setPicked(Object.fromEntries(nextCandidates.map(c => [c.id, c.candidate_concept_id ?? undefined])))
    } catch (e) {
      setError(getApiErrorMessage(e, '解析候选加载失败，请重试'))
    } finally {
      setLoading(false)
    }
  }, [materialId, open])

  useEffect(() => {
    void load()
  }, [load])

  const decide = async (candidate: ResolutionCandidate, action: ResolutionAction) => {
    const conceptId = picked[candidate.id]
    if ((action === 'link' || action === 'link_add_alias') && !conceptId) {
      toast.warning('请先选择要关联的概念')
      return
    }
    setBusyId(candidate.id)
    try {
      await resolveKnowledgeCandidate(candidate.id, {
        action,
        concept_id: conceptId,
        concept_name: action === 'create_new' ? candidate.mention_text : undefined,
      })
      setCandidates(list => list.filter(c => c.id !== candidate.id))
      toast.success(action === 'reject' ? '已忽略该概念提及' : action === 'create_new' ? '已创建概念并完成关联' : '概念关联已确认')
      await onResolved()
    } catch (e) {
      toast.error(getApiErrorMessage(e, '解析操作失败，请重试'))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <Drawer
      open={open}
      onOpenChange={onOpenChange}
      width={34}
      title={
        <span className={s.drawerTitle}>
          概念解析
          {!loading && !error && <Badge tone={candidates.length > 0 ? 'warning' : 'success'}>{candidates.length} 项待确认</Badge>}
        </span>
      }
      description={`${materialTitle ? `核对《${materialTitle}》中抽取到的概念提及。` : '核对抽取到的概念提及。'}语义相似只提供建议，确认前不会合并或改写概念。`}
    >
      <div className={s.drawerLead}>
        <LinkButton
          onClick={() => {
            onOpenChange(false)
            navigate('/mastery?view=concepts')
          }}
        >
          <GitMerge aria-hidden />
          去掌握度合并重复概念
        </LinkButton>
      </div>

      {error ? (
        <Notice
          tone="danger"
          title="无法加载解析候选"
          actions={
            <Button size="sm" onClick={() => void load()}>
              重试
            </Button>
          }
        >
          {error}
        </Notice>
      ) : loading ? (
        <div className={s.stack}>
          {[0, 1, 2].map(i => (
            <Skeleton key={i} height={132} radius={10} />
          ))}
        </div>
      ) : candidates.length === 0 ? (
        <Empty icon={<Check />} title="没有待确认的概念提及" body="新的抽取完成后，需要人工确认的提及会出现在这里。" />
      ) : (
        <ul className={s.candidates}>
          {candidates.map(c => {
            const busy = busyId === c.id
            const chosen = picked[c.id]
            return (
              <li key={c.id} className={s.candidate}>
                <div className={s.candidateHead}>
                  <b className={s.mention}>{c.mention_text}</b>
                  <Badge variant="outline">{RELATION_LABEL[c.relation_type] ?? c.relation_type}</Badge>
                  {c.candidate_concept_name && (
                    <Badge tone="ink">
                      建议 {c.candidate_concept_name} · {Math.round((c.scores?.combined ?? 0) * 100)}%
                    </Badge>
                  )}
                </div>
                <p className={s.candidateContext}>{c.claim_statement || c.mention_context}</p>
                <ConceptPicker
                  options={concepts}
                  value={chosen}
                  disabled={busy}
                  label={`为 ${c.mention_text} 选择已有概念`}
                  placeholder="搜索已有概念"
                  onChange={id => setPicked(p => ({ ...p, [c.id]: id }))}
                />
                <div className={s.candidateActions}>
                  <Button size="sm" variant="primary" icon={<Check />} loading={busy} disabled={!chosen} onClick={() => void decide(c, 'link')}>
                    仅关联本次
                  </Button>
                  <Button size="sm" icon={<Tags />} disabled={busy || !chosen} onClick={() => void decide(c, 'link_add_alias')}>
                    关联并设为别名
                  </Button>
                  <Button size="sm" variant="ghost" icon={<Plus />} disabled={busy} onClick={() => void decide(c, 'create_new')}>
                    新建“{c.mention_text}”
                  </Button>
                  <Button size="sm" variant="danger" icon={<Ban />} disabled={busy} onClick={() => void decide(c, 'reject')}>
                    忽略
                  </Button>
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </Drawer>
  )
}
