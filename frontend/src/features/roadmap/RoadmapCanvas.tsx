import { useEffect, useState } from 'react'
import { ArrowDown, ArrowLeft, ArrowUp, CheckCircle2, FileInput, Plus, Save, Trash2 } from 'lucide-react'
import { Button, Confirm, Notice, Select } from '../../ui'
import { tr, trf } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  confirmRoadmapDraft, createRoadmapDraft, editRoadmapCanvas, getRoadmapDraft, getPendingRoadmapDraft,
  importRoadmapCanvas, suggestRoadmapNodeEdit, type LearningRoadmap, type RoadmapCanvasOperation,
  type RoadmapDraft, type RoadmapNode, type RoadmapNodeSuggestion, type RoadmapStage,
} from '../../services/learningRoadmapApi'
import s from './roadmapCanvas.module.css'

type NodeText = 'title' | 'why' | 'criteria'
type NodeEditor = Record<NodeText, string> & {
  kind: 'node'; node: RoadmapNode; required: boolean
  manual?: Partial<Record<NodeText, boolean>>; aiNote?: string
}

type Editor =
  | { kind: 'stage'; stage: RoadmapStage; title: string; objective: string; exit: string }
  | NodeEditor
  | { kind: 'new_node'; stageKey: string; title: string }
  | { kind: 'new_stage'; title: string; firstNode: string }

function previewSuggestion(edit: NodeEditor, reply: RoadmapNodeSuggestion): NodeEditor {
  if (reply.status === 'unchanged') return { ...edit, aiNote: tr('建议与草案相比无变化，已保留当前编辑。') }
  const fields = reply.suggested
  if (reply.status === 'not_generated' || !fields || ![fields.title, fields.why, fields.assessment_criteria]
    .some(value => typeof value === 'string' && value.trim())) {
    return { ...edit, aiNote: tr('AI 未生成有效建议，已保留当前编辑。可以修改要求后重试。') }
  }

  // Compare with the saved node, but merge into the latest editor, including edits made in flight.
  const next = { ...edit }
  let changed = false
  let skipped = false
  for (const key of ['title', 'why', 'criteria'] as const) {
    const field = key === 'criteria' ? 'assessment_criteria' : key
    const value = fields[field]
    if (typeof value !== 'string' || !value.trim() || value === edit.node[field] || value === edit[key]) continue
    if (edit.manual?.[key]) {
      skipped = true
      continue
    }
    next[key] = value
    changed = true
  }
  if (!changed) next.aiNote = tr(skipped ? '已保留手动修改，卡片无变化。' : '卡片无变化，已保留当前编辑。')
  else if (skipped) next.aiNote = tr('已保留手动修改，仅填入其他建议，尚未保存。')
  else next.aiNote = trf('AI 建议已填入卡片，尚未保存。{0}', [reply.reason]).trimEnd()
  return next
}

export function RoadmapCanvas({
  roadmap, initialImport, initialDraftId, onClose, onDraft, onConfirmed,
}: {
  roadmap: LearningRoadmap
  initialImport?: string
  initialDraftId?: number | null
  onClose: () => void
  onDraft: (id: number | null) => void
  onConfirmed: () => Promise<unknown> | unknown
}) {
  const [goalId, setGoalId] = useState(roadmap.goal?.id ?? roadmap.goal_options[0]?.id ?? 0)
  const [source, setSource] = useState(initialImport || '')
  const [aiParse, setAiParse] = useState(false)
  const [draft, setDraft] = useState<RoadmapDraft | null>(null)
  const [pending, setPending] = useState<RoadmapDraft | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [edit, setEdit] = useState<Editor | null>(null)
  const [remove, setRemove] = useState<RoadmapCanvasOperation | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [directionAck, setDirectionAck] = useState(false)
  const [autoShift, setAutoShift] = useState(false)
  const [aiInstruction, setAiInstruction] = useState('')

  const openEdit = (next: Editor | null) => {
    setEdit(next)
    setAiInstruction('')
    setError(null)
  }

  const changeText = (key: NodeText, value: string) => {
    setEdit(prev => {
      if (!prev) return prev
      if (prev.kind !== 'node') return key === 'title' ? { ...prev, title: value } : prev
      return { ...prev, [key]: value, manual: { ...prev.manual, [key]: true } }
    })
  }

  useEffect(() => {
    if (initialImport) setSource(initialImport)
  }, [initialImport])

  useEffect(() => {
    if (!initialDraftId) return
    let alive = true
    void getRoadmapDraft(initialDraftId).then(result => {
      if (alive && result.status === 'draft') setDraft(result)
    }).catch(err => { if (alive) setError(getApiErrorMessage(err, '读取草案失败')) })
    return () => { alive = false }
  }, [initialDraftId])

  useEffect(() => {
    if (!goalId || initialDraftId) return
    let alive = true
    void getPendingRoadmapDraft(goalId).then(result => { if (alive) setPending(result) })
      .catch(() => { if (alive) setPending(null) })
    return () => { alive = false }
  }, [goalId, initialDraftId])

  const start = async () => {
    if (!goalId || loading) return
    setLoading(true)
    setError(null)
    try {
      const result = source.trim()
        ? await importRoadmapCanvas(goalId, source.trim(), 'auto', aiParse)
        : await createRoadmapDraft({ goal_id: goalId, use_ai_summary: false })
      setDraft(result)
      setPending(null)
      openEdit(null)
      onDraft(result.id)
    } catch (err) {
      setError(getApiErrorMessage(err, '生成草案失败，请检查输入格式'))
    } finally {
      setLoading(false)
    }
  }

  const apply = async (op: RoadmapCanvasOperation) => {
    if (!draft || loading) return
    setLoading(true)
    setError(null)
    try {
      const result = await editRoadmapCanvas(draft.id, draft.revision, op)
      setDraft(result)
      openEdit(null)
    } catch (err) {
      setError(getApiErrorMessage(err, '编辑失败，请检查节点关联或刷新草案'))
    } finally {
      setLoading(false)
    }
  }

  const saveEdit = () => {
    if (!edit) return
    if (edit.kind === 'stage') {
      void apply({ action: 'stage_edit', stage_key: edit.stage.key, title: edit.title,
        objective: edit.objective, exit_criteria: edit.exit })
    } else if (edit.kind === 'node') {
      void apply({ action: 'node_edit', node_key: edit.node.key,
        title: edit.title, why: edit.why, assessment_criteria: edit.criteria, required: edit.required })
    } else if (edit.kind === 'new_node') {
      void apply({ action: 'node_add', stage_key: edit.stageKey, title: edit.title })
    } else {
      void apply({ action: 'stage_add', title: edit.title, first_node_title: edit.firstNode })
    }
  }

  const suggestLocal = async () => {
    if (!draft || !edit || edit.kind !== 'node' || !aiInstruction.trim() || loading) return
    setLoading(true)
    setError(null)
    setEdit({ ...edit, aiNote: undefined })
    try {
      const reply = await suggestRoadmapNodeEdit(draft.id, draft.revision, edit.node.key, aiInstruction.trim())
      if (reply.draft_id !== draft.id || reply.revision !== draft.revision || reply.node_key !== edit.node.key) {
        throw new Error(tr('草案或节点已变化，请重新打开编辑器'))
      }
      setEdit(prev => prev?.kind === 'node' && prev.node === edit.node ? previewSuggestion(prev, reply) : prev)
    } catch (err) {
      const aiNote = trf('AI 未生成建议，已保留当前编辑。{0}', [getApiErrorMessage(err, '请稍后重试。')])
      setEdit(prev => prev?.kind === 'node' && prev.node === edit.node ? { ...prev, aiNote } : prev)
    } finally {
      setLoading(false)
    }
  }

  const confirm = async () => {
    if (!draft || loading) return
    if (draft.diff?.direction_changed && !directionAck) {
      setError('路线方向已变化，需要先在画布上明确勾选长期方向切换确认。')
      setConfirmOpen(false)
      return
    }
    setLoading(true)
    setError(null)
    try {
      await confirmRoadmapDraft(draft.id, {
        expected_revision: draft.revision,
        preview_hash: draft.preview_hash,
        auto_shift_unlocked: autoShift,
        direction_change_acknowledged: directionAck,
      })
      await onConfirmed()
      onDraft(null)
      onClose()
    } catch (err) {
      setError(getApiErrorMessage(err, '确认失败，草案可能已经变化'))
    } finally {
      setLoading(false)
      setConfirmOpen(false)
    }
  }

  const editor = edit && (
    <div className={s.editor} aria-label="编辑当前卡片">
      <label>标题<input maxLength={200} value={edit.title}
        onChange={event => changeText('title', event.target.value)} /></label>
      {edit.kind === 'stage' && <>
        <label>学习目标<textarea rows={2} maxLength={1000} value={edit.objective}
          onChange={event => setEdit(prev => prev?.kind === 'stage' ? { ...prev, objective: event.target.value } : prev)} /></label>
        <label>阶段验收<textarea rows={2} maxLength={1000} value={edit.exit}
          onChange={event => setEdit(prev => prev?.kind === 'stage' ? { ...prev, exit: event.target.value } : prev)} /></label>
      </>}
      {edit.kind === 'node' && <>
        <label>为什么要学<textarea rows={2} maxLength={1500} value={edit.why}
          onChange={event => changeText('why', event.target.value)} /></label>
        <label>独立验收标准<textarea rows={2} maxLength={1500} value={edit.criteria}
          onChange={event => changeText('criteria', event.target.value)} /></label>
        <div className={s.aiLocal}>
          <label>让 AI 只修改这张卡片
            <input value={aiInstruction} maxLength={2500} placeholder="例如：把这个节点的验收标准改成可运行的实践测试"
              onChange={e => setAiInstruction(e.target.value)}/>
          </label>
          <Button size="sm" variant="secondary" disabled={loading || !aiInstruction.trim()}
            onClick={() => void suggestLocal()}>生成局部建议（仅预览）</Button>
          {edit.aiNote && <p role="status">{edit.aiNote}</p>}
        </div>
        <label className={s.check}><input type="checkbox" checked={edit.required}
          onChange={event => setEdit(prev => prev?.kind === 'node' ? { ...prev, required: event.target.checked } : prev)} />必修节点</label>
      </>}
      {edit.kind === 'new_stage' && <label>首个知识节点<input maxLength={200} value={edit.firstNode}
        onChange={event => setEdit(prev => prev?.kind === 'new_stage' ? { ...prev, firstNode: event.target.value } : prev)} /></label>}
      <div className={s.editorActions}>
        <Button size="sm" variant="secondary" onClick={() => openEdit(null)}>取消</Button>
        <Button size="sm" disabled={loading || !edit.title.trim() || (edit.kind === 'new_stage' && !edit.firstNode.trim())}
          onClick={saveEdit}><Save size={14} /> 保存该卡片</Button>
      </div>
    </div>
  )

  return (
    <section className={s.canvas} aria-label="学习路线草案画布">
      <header className={s.top}>
        <div>
          <p className={s.kicker}>学习路线 / 可编辑草案</p>
          <h2>路线规划画布</h2>
          <p>导入现成方案，或从当前目标生成草案；所有修改仅影响草案，确认后才更新正式路线。</p>
        </div>
        <Button size="sm" variant="secondary" onClick={onClose}><ArrowLeft size={15}/> 返回路线</Button>
      </header>
      {error && <Notice tone="danger">{error}</Notice>}
      {!draft ? (
        <div className={s.importPanel}>
          <label>学习目标
            <Select
              ariaLabel="学习目标"
              value={goalId ? String(goalId) : undefined}
              onValueChange={v => setGoalId(Number(v))}
              options={roadmap.goal_options.map(goal => ({ value: String(goal.id), label: goal.title }))}
            />
          </label>
          <label>粘贴其他平台整理的路线（可选）
            <textarea rows={9} value={source} maxLength={80000} placeholder={'## 阶段一：工程基础\n- Python async\n- FastAPI\n\n## 阶段二：Agent\n- Tool Calling\n- Checkpoint\n\n也支持包含 stages / nodes 的 JSON'}
              onChange={event => setSource(event.target.value)}/>
          </label>
          <label className={s.check}>
            <input type="checkbox" checked={aiParse} onChange={event => setAiParse(event.target.checked)} />
            内容较零散时，允许 AI 整理出阶段与节点（仅规则解析失败时调用模型，可能产生费用）
          </label>
          <p className={s.note}>默认只按原文解析明确的阶段与节点。启用 AI 整理后仍需预览校对；不能把未验证的能力当作已掌握。</p>
          {!goalId && <Notice tone="danger">尚无学习目标，请先到目标页面创建 Goal。</Notice>}
          {pending && <div className={s.resume}>
            <strong>发现未完成的路线草案 v{pending.version}</strong>
            <span>{pending.route.stages.length} 个阶段，之前的卡片修改仍保留。</span>
            <Button variant="secondary" size="sm" onClick={() => { setDraft(pending); onDraft(pending.id) }}>
              继续编辑上次的草案
            </Button>
          </div>}
          <Button disabled={!goalId || loading} loading={loading} onClick={() => void start()}>
            <FileInput size={16}/> {source.trim() ? '解析并预览路线' : '创建当前目标的路线草案'}
          </Button>
        </div>
      ) : <>
        <div className={s.summary}>
          <span>草案 v{draft.version} · 修订 {draft.revision}</span>
          <strong>{draft.route.stages.length} 个阶段 / {draft.route.stages.reduce((n, stage) => n + stage.nodes.length, 0)} 个节点</strong>
          <span>新增 {draft.diff?.added_node_keys.length ?? 0} · 移除 {draft.diff?.removed_node_keys.length ?? 0}{draft.diff?.order_changed ? ' · 顺序有调整' : ''}</span>
          <span>尚未应用到正式路线</span>
        </div>
        <div className={s.stages}>
          {draft.route.stages.map((stage, i) => (
            <article key={stage.key} className={s.stageCard}>
              <div className={s.stageTop}>
                <div><span className={s.stageNo}>STAGE {String(i + 1).padStart(2, '0')}</span>
                  <h3>{stage.title}</h3><p>{stage.objective}</p></div>
                <div className={s.inlineActions}>
                  <button type="button" aria-label={'编辑阶段：' + stage.title} disabled={loading} onClick={() => openEdit({
                    kind: 'stage', stage, title: stage.title, objective: stage.objective, exit: stage.exit_criteria,
                  })}>编辑</button>
                  <button type="button" title="上移阶段" disabled={loading || i === 0}
                    onClick={() => void apply({ action: 'stage_move', stage_key: stage.key, index: i - 1 })}><ArrowUp size={15}/></button>
                  <button type="button" title="下移阶段" disabled={loading || i === draft.route.stages.length - 1}
                    onClick={() => void apply({ action: 'stage_move', stage_key: stage.key, index: i + 1 })}><ArrowDown size={15}/></button>
                  <button type="button" title="移除阶段" disabled={loading || draft.route.stages.length === 1}
                    onClick={() => setRemove({ action: 'stage_remove', stage_key: stage.key })}><Trash2 size={15}/></button>
                </div>
              </div>
              {edit?.kind === 'stage' && edit.stage.key === stage.key && editor}
              <div className={s.nodeCards}>
                {stage.nodes.map((node, j) => (
                  <div key={node.key} className={s.nodeCard}>
                    <div className={s.nodeTop}>
                      <div><span className={s.nodeIndex}>{j + 1}</span>
                        <strong>{node.title}</strong>
                        <small>{node.status_label}{node.review_due ? ' · 复习到期' : ''} · {node.required ? '必修' : '选修'}</small></div>
                      <div className={s.inlineActions}>
                        <button type="button" aria-label={'编辑节点：' + node.title} disabled={loading}
                          onClick={() => openEdit({ kind: 'node', node, title: node.title,
                            why: node.why, criteria: node.assessment_criteria, required: node.required })}>编辑</button>
                        <button type="button" title="上移节点" disabled={loading || j === 0}
                          onClick={() => void apply({ action: 'node_move', node_key: node.key, target_stage_key: stage.key, index: j - 1 })}><ArrowUp size={14}/></button>
                        <button type="button" title="下移节点" disabled={loading || j === stage.nodes.length - 1}
                          onClick={() => void apply({ action: 'node_move', node_key: node.key, target_stage_key: stage.key, index: j + 1 })}><ArrowDown size={14}/></button>
                        <button type="button" title="删除节点" disabled={loading || stage.nodes.length === 1}
                          onClick={() => setRemove({ action: 'node_remove', node_key: node.key })}><Trash2 size={14}/></button>
                      </div>
                    </div>
                    <p>{node.why}</p>
                    <small>验收：{node.assessment_criteria}</small>
                    {edit?.kind === 'node' && edit.node.key === node.key && editor}
                  </div>
                ))}
                {edit?.kind === 'new_node' && edit.stageKey === stage.key && editor}
                <button type="button" className={s.addCard} disabled={loading}
                  onClick={() => openEdit({ kind: 'new_node', stageKey: stage.key, title: '' })}>
                  <Plus size={15}/> 新增知识节点
                </button>
              </div>
              <div className={s.stageExit}>阶段验收：{stage.exit_criteria}</div>
            </article>
          ))}
        </div>
        {edit?.kind === 'new_stage' && editor}
        <Button size="sm" variant="secondary" disabled={loading} onClick={() => openEdit({
          kind: 'new_stage', title: '', firstNode: '',
        })}><Plus size={15}/> 新增阶段</Button>
        {draft?.diff?.direction_changed && <label className={s.check}>
          <input type="checkbox" checked={directionAck} onChange={e => setDirectionAck(e.target.checked)}/>
          我确认要切换长期学习方向（旧版本会保留）
        </label>}
        <div className={s.confirmBar}>
          <div><strong>确认前请检查</strong><p>修改只保存到草案。已有任务、学习证据和旧版本不会直接覆盖。</p></div>
          <Button loading={loading} disabled={loading} onClick={() => setConfirmOpen(true)}>
            <CheckCircle2 size={16}/> 查看确认信息
          </Button>
        </div>
      </>}
      <Confirm open={remove !== null} onOpenChange={v => { if (!v) setRemove(null) }}
        tone="danger" title="从草案删除这个卡片？"
        description="只影响待确认的路线草案；已绑定真实任务的节点会被后端阻止删除。"
        confirmLabel="从草案删除" onConfirm={async () => {
          if (remove) await apply(remove)
          setRemove(null)
        }}/>
      <Confirm open={confirmOpen} onOpenChange={setConfirmOpen} title="确认这份路线成为正式版本？"
        description={'将激活草案 v' + (draft?.version ?? '') + '，旧版将归档。此操作不自动认定任何技能已掌握，也不自动创建学习任务。'}
        confirmLabel="确认并应用路线" onConfirm={confirm}/>
      {draft && <label className={s.check}><input type="checkbox" checked={autoShift}
        onChange={e => setAutoShift(e.target.checked)}/>允许系统以后调整未锁定日程（不改变长期路线）</label>}
    </section>
  )
}
