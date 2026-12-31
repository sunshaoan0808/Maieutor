import { useContext, useRef, useState } from 'react'
import { QueryClientContext, type QueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  ArrowUpRight,
  BookPlus,
  Brain,
  Calendar,
  CalendarClock,
  Check,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  Compass,
  Dna,
  FilePenLine,
  FileText,
  Folder,
  FolderInput,
  Globe,
  Image as ImageIcon,
  Layers,
  ListChecks,
  Network,
  Pencil,
  Plus,
  RefreshCw,
  ShieldCheck,
  Target,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import { apiFetch } from '../../services/apiClient'
import type { ChatActionDraft } from '../../services/chatApi'
import type { AgentWriteDraftResponse, AgentWriteIntent } from '../../services/agentApi'
import { navigateApp } from '../../app/appNavigation'
import { qk, queryClient } from '../../app/queryClient'
import { syncEngine } from '../../sync/SyncEngine'
import { WriteDraftDialog } from './WriteDraftDialog'
import { PlanProposalCard } from '../learning/PlanProposalCard'
import { Badge, Button, Dialog, Field, GlassCapsule, IconButton, Input, SplitAction, Textarea, toast } from '../../ui'
import { useLocaleStore } from '../../i18n'
import s from './actionDraftCards.module.css'

type BadgeTone = 'neutral' | 'ink' | 'evidence' | 'success' | 'warning' | 'danger'

const titleZh: Record<ChatActionDraft['intent'], string> = {
  create_note: '准备创建笔记',
  create_goal_tasks: '准备创建学习任务',
  propose_study_plan: '准备学习方案',
  add_daily_plan_items: '准备添加今日计划',
  create_review_cards: '准备创建复习卡',
  add_wrong_question: '准备加入错题本',
  import_material: '准备收入资料库',
  add_concept_links: '准备写入知识星图',
  complete_task: '准备任务打卡完成',
  create_learning_roadmap: '准备新建学习路线',
  manage_memories: '准备整理长期记忆',
  update_learner_dna: '准备更新学习 DNA',
  update_note: '准备修订笔记',
  organize_materials: '准备整理资料目录',
  update_review_card: '准备精修复习卡',
  update_wrong_question: '准备补充错题复盘',
  update_task: '准备调整学习任务',
  update_material_distillation: '准备修订资料蒸馏',
  report_question_dispute: '准备标记争议题纠错',
  update_goal: '准备调整学习目标',
}

const titleEn: Record<ChatActionDraft['intent'], string> = {
  create_note: 'Create a note',
  create_goal_tasks: 'Create learning tasks',
  propose_study_plan: 'Study plan alternatives',
  add_daily_plan_items: 'Add items to the daily plan',
  create_review_cards: 'Create review cards',
  add_wrong_question: 'Add a mistake to the notebook',
  import_material: 'Import into Materials',
  add_concept_links: 'Add to Knowledge Graph',
  complete_task: 'Mark task completed',
  create_learning_roadmap: 'Create learning roadmap',
  manage_memories: 'Manage long-term memories',
  update_learner_dna: 'Update Learner DNA',
  update_note: 'Update note',
  organize_materials: 'Organize materials',
  update_review_card: 'Update review card',
  update_wrong_question: 'Update mistake analysis',
  update_task: 'Update learning task',
  update_material_distillation: 'Update material distillation',
  report_question_dispute: 'Report question dispute',
  update_goal: 'Update learning goal',
}

const CONFIRM_LABEL_ZH: Partial<Record<ChatActionDraft['intent'], string>> = {
  import_material: '确认收入资料库',
  add_concept_links: '确认写入知识星图',
  complete_task: '确认打卡完成',
  create_learning_roadmap: '确认生成学习路线',
  manage_memories: '确认执行记忆操作',
  update_learner_dna: '确认更新学习 DNA',
  update_note: '确认更新笔记',
  organize_materials: '确认归类整理',
  update_review_card: '确认修订卡片',
  update_wrong_question: '确认补充复盘',
  update_task: '确认调整任务',
  update_material_distillation: '确认更新蒸馏',
  report_question_dispute: '确认标记纠错',
  update_goal: '确认调整目标',
}

const CONFIRM_LABEL_EN: Partial<Record<ChatActionDraft['intent'], string>> = {
  import_material: 'Import to Materials',
  add_concept_links: 'Add to Knowledge Graph',
  complete_task: 'Mark completed',
  create_learning_roadmap: 'Create roadmap',
  manage_memories: 'Apply memory changes',
  update_learner_dna: 'Update Learner DNA',
  update_note: 'Update note',
  organize_materials: 'Apply organization',
  update_review_card: 'Update card',
  update_wrong_question: 'Save analysis',
  update_task: 'Update task',
  update_material_distillation: 'Save distillation',
  report_question_dispute: 'Submit dispute',
  update_goal: 'Update goal',
}

const MEMORY_OP_META: Record<string, { zh: string; en: string; tone: BadgeTone }> = {
  update: { zh: '修订', en: 'Update', tone: 'ink' },
  delete: { zh: '删除', en: 'Delete', tone: 'danger' },
  lock: { zh: '锁定', en: 'Lock', tone: 'evidence' },
  unlock: { zh: '解锁', en: 'Unlock', tone: 'neutral' },
  approve_compaction: { zh: '确认合并', en: 'Approve merge', tone: 'success' },
  dismiss_compaction: { zh: '忽略合并', en: 'Dismiss merge', tone: 'neutral' },
  resolve_conflict: { zh: '化解冲突', en: 'Resolve conflict', tone: 'warning' },
}

const MEMORY_CATEGORY_ZH: Record<string, string> = {
  goal: '目标',
  preference: '偏好与风格',
  style: '偏好与风格',
  weakness: '薄弱点',
  strength: '优势',
  habit: '学习习惯',
  strategy: '学习策略',
  context: '背景',
  background: '背景',
  knowledge: '知识点',
}

const MEMORY_CATEGORY_EN: Record<string, string> = {
  goal: 'Goal',
  preference: 'Preference',
  style: 'Style',
  weakness: 'Weakness',
  strength: 'Strength',
  habit: 'Habit',
  strategy: 'Strategy',
  context: 'Context',
  background: 'Background',
  knowledge: 'Knowledge',
}

const DNA_FIELD_LABELS_ZH: Record<string, string> = {
  identity_summary: '学习者画像摘要',
  thinking_style: '思维方式',
  learning_preferences: '学习偏好',
  transfer_rules: '跨章迁移习惯',
  pitfalls_and_blindspots: '易踩坑点',
  voice_and_boundaries: '表达与边界',
  absorption_style: '知识吸收方式',
  study_rhythm: '学习节奏',
  recurring_blind_spots: '高频盲区',
  mental_model_shifts: '思维跃迁习惯',
  honest_limits: '认知边界与前提',
  calibration_shots: '回应风格示范',
}

const DNA_FIELD_LABELS_EN: Record<string, string> = {
  identity_summary: 'Learner summary',
  thinking_style: 'Thinking style',
  learning_preferences: 'Learning preferences',
  transfer_rules: 'Cross-chapter transfer',
  pitfalls_and_blindspots: 'Pitfalls & blind spots',
  voice_and_boundaries: 'Voice & boundaries',
  absorption_style: 'Absorption style',
  study_rhythm: 'Study rhythm',
  recurring_blind_spots: 'Recurring blind spots',
  mental_model_shifts: 'Mental model shifts',
  honest_limits: 'Honest limits',
  calibration_shots: 'Calibration examples',
}

const DNA_SUBFIELD_LABELS_ZH: Record<string, string> = {
  preferred_tone: '偏好语气',
  tone: '表达语气',
  avoid: '避免方式',
  visual_preference: '图示偏好',
  boundaries: '互动边界',
  pattern: '规律',
  current_habit: '当前习惯',
  gentle_shift: '建议微调',
  scope: '适用范围',
  evidence_count: '证据次数',
  good_example: '理想示例',
  bad_example: '避免示例',
}

const DNA_SUBFIELD_LABELS_EN: Record<string, string> = {
  preferred_tone: 'Preferred tone',
  tone: 'Tone',
  avoid: 'Avoid',
  visual_preference: 'Visual preference',
  boundaries: 'Boundaries',
  pattern: 'Pattern',
  current_habit: 'Current habit',
  gentle_shift: 'Gentle shift',
  scope: 'Scope',
  evidence_count: 'Evidence count',
  good_example: 'Good example',
  bad_example: 'Avoid example',
}

const MASTERY_STATUS_META: Record<string, { zh: string; en: string; tone: BadgeTone }> = {
  mastered: { zh: '已掌握', en: 'Mastered', tone: 'success' },
  improving: { zh: '巩固中', en: 'Improving', tone: 'evidence' },
  reviewing: { zh: '巩固中', en: 'Reviewing', tone: 'evidence' },
  in_progress: { zh: '巩固中', en: 'In progress', tone: 'evidence' },
  unmastered: { zh: '待攻克', en: 'Needs review', tone: 'warning' },
  needs_review: { zh: '待攻克', en: 'Needs review', tone: 'warning' },
  weak: { zh: '待攻克', en: 'Weak', tone: 'warning' },
  active: { zh: '待攻克', en: 'Active', tone: 'warning' },
}

const PRIORITY_META: Record<string, { zh: string; en: string; tone: BadgeTone }> = {
  high: { zh: '高优先级', en: 'High priority', tone: 'danger' },
  urgent: { zh: '高优先级', en: 'Urgent', tone: 'danger' },
  p1: { zh: '高优先级', en: 'P1', tone: 'danger' },
  medium: { zh: '中优先级', en: 'Medium priority', tone: 'warning' },
  normal: { zh: '中优先级', en: 'Normal priority', tone: 'warning' },
  p2: { zh: '中优先级', en: 'P2', tone: 'warning' },
  low: { zh: '低优先级', en: 'Low priority', tone: 'neutral' },
  p3: { zh: '低优先级', en: 'P3', tone: 'neutral' },
}

const RELATION_TYPE_ZH: Record<string, string> = {
  prerequisite: '前置依赖',
  extends: '延伸拓展',
  contrasts: '对比区分',
  causes: '因果驱动',
  part_of: '属于',
  related: '关联',
}

const RELATION_TYPE_EN: Record<string, string> = {
  prerequisite: 'Prerequisite',
  extends: 'Extends',
  contrasts: 'Contrasts',
  causes: 'Causes',
  part_of: 'Part of',
  related: 'Related',
}

const NOTE_TYPE_ZH: Record<string, string> = {
  general: '普通',
  idea: '灵感',
  method: '方法',
  summary: '总结',
  question: '问题',
  resource: '资料',
}

const NOTE_TYPE_EN: Record<string, string> = {
  general: 'General',
  idea: 'Idea',
  method: 'Method',
  summary: 'Summary',
  question: 'Question',
  resource: 'Resource',
}

const TASK_TYPE_ZH: Record<string, string> = {
  learn: '学习',
  review: '复习',
  practice: '练习',
  summarize: '总结',
}

const TASK_TYPE_EN: Record<string, string> = {
  learn: 'Learn',
  review: 'Review',
  practice: 'Practice',
  summarize: 'Summarize',
}

const EXISTING_EDITOR = new Set<ChatActionDraft['intent']>([
  'create_note',
  'create_goal_tasks',
  'add_daily_plan_items',
])

const EDITABLE_INTENTS = new Set<ChatActionDraft['intent']>([
  'create_note',
  'create_goal_tasks',
  'add_daily_plan_items',
  'create_review_cards',
  'add_wrong_question',
  'import_material',
  'update_note',
  'update_review_card',
])

type DraftMemoryOperation = {
  op: string
  memory_id?: number | string
  proposal_id?: number | string
  memory_value: string
  current_value: string
  category: string
  reason: string
}

type DraftMaterialMove = {
  material_id: number | string
  current_title: string
  target_folder: string
  new_name: string
}

type DraftTaskItem = {
  title?: string
  description?: string
  task_type?: string
  planned_date?: string | null
}

type DraftReviewCardItem = {
  front: string
  back: string
  tags: string
}

type DraftConceptItem = {
  name: string
  summary: string
  domain: string
}

type DraftConceptEdgeItem = {
  source: string
  target: string
  relation_type: string
  note: string
}

type DraftRoadmapStageItem = {
  title: string
  objective: string
  nodes: Array<{ title: string; objective: string }>
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function asPositiveInt(value: unknown): number | null {
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isInteger(n) && n > 0 ? n : null
}

function asNonNegativeInt(value: unknown): number {
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0
}

function asStringList(value: unknown): string[] {
  if (Array.isArray(value)) return value.map(item => String(item ?? '').trim()).filter(Boolean)
  if (typeof value === 'string') return value.split(/[,，\s]+/).map(item => item.trim()).filter(Boolean)
  return []
}

function asTaskItems(value: unknown): DraftTaskItem[] {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is DraftTaskItem => Boolean(item && typeof item === 'object'))
}

function asReviewCards(value: unknown): DraftReviewCardItem[] {
  if (!Array.isArray(value)) return []
  return value
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
    .map(item => ({
      front: typeof item.front === 'string' ? item.front : '',
      back: typeof item.back === 'string' ? item.back : '',
      tags: typeof item.tags === 'string' ? item.tags : asStringList(item.tags).join(', '),
    }))
}

function asConceptItems(value: unknown): DraftConceptItem[] {
  if (!Array.isArray(value)) return []
  return value
    .map(asRecord)
    .filter((item): item is Record<string, unknown> => Boolean(item))
    .map(item => ({
      name: asString(item.name),
      summary: asString(item.summary),
      domain: asString(item.domain),
    }))
    .filter(item => Boolean(item.name))
}

function asConceptEdges(value: unknown): DraftConceptEdgeItem[] {
  if (!Array.isArray(value)) return []
  return value
    .map(asRecord)
    .filter((item): item is Record<string, unknown> => Boolean(item))
    .map(item => ({
      source: asString(item.source),
      target: asString(item.target),
      relation_type: asString(item.relation_type) || 'related',
      note: asString(item.note),
    }))
    .filter(item => Boolean(item.source && item.target))
}

function asRoadmapStages(value: unknown): DraftRoadmapStageItem[] {
  if (!Array.isArray(value)) return []
  return value
    .map(asRecord)
    .filter((item): item is Record<string, unknown> => Boolean(item))
    .map(stage => {
      const rawNodes = Array.isArray(stage.nodes) ? stage.nodes : []
      const nodes = rawNodes
        .map(asRecord)
        .filter((node): node is Record<string, unknown> => Boolean(node))
        .map(node => ({
          title: asString(node.title),
          objective: asString(node.objective),
        }))
        .filter(node => Boolean(node.title))
      return {
        title: asString(stage.title),
        objective: asString(stage.objective),
        nodes,
      }
    })
    .filter(stage => Boolean(stage.title))
}

function asMemoryOperations(value: unknown): DraftMemoryOperation[] {
  if (!Array.isArray(value)) return []
  return value
    .map(asRecord)
    .filter((item): item is Record<string, unknown> => Boolean(item))
    .map(item => ({
      op: asString(item.op) || 'update',
      memory_id:
        typeof item.memory_id === 'number' || typeof item.memory_id === 'string'
          ? item.memory_id
          : undefined,
      proposal_id:
        typeof item.proposal_id === 'number' || typeof item.proposal_id === 'string'
          ? item.proposal_id
          : undefined,
      memory_value: asString(item.memory_value) || asString(item.new_value) || asString(item.value),
      current_value: asString(item.current_value) || asString(item.old_value),
      category: asString(item.category),
      reason: asString(item.reason),
    }))
}

function asMaterialMoves(value: unknown): DraftMaterialMove[] {
  if (!Array.isArray(value)) return []
  return value
    .map(asRecord)
    .filter((item): item is Record<string, unknown> => Boolean(item))
    .map(item => ({
      material_id:
        typeof item.material_id === 'number' || typeof item.material_id === 'string'
          ? item.material_id
          : '',
      current_title: asString(item.current_title) || asString(item.title),
      target_folder: asString(item.target_folder) || asString(item.folder_path),
      new_name: asString(item.new_name) || asString(item.new_title),
    }))
    .filter(item => Boolean(item.target_folder || item.new_name || item.current_title))
}

function formatDnaKeyLabel(key: string, en: boolean, isSub = false): string {
  const dict = isSub
    ? (en ? DNA_SUBFIELD_LABELS_EN : DNA_SUBFIELD_LABELS_ZH)
    : (en ? DNA_FIELD_LABELS_EN : DNA_FIELD_LABELS_ZH)
  if (dict[key]) return dict[key]
  return key.replace(/_/g, ' ')
}

function renderDnaPatchValue(value: unknown, en: boolean) {
  if (typeof value === 'string') {
    return <p className={s.dnaFieldValue}>{value}</p>
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return <p className={s.dnaFieldValue}>{String(value)}</p>
  }
  if (Array.isArray(value)) {
    const items = value.filter(item => item !== null && item !== undefined && item !== '')
    if (!items.length) return <p className={s.previewMeta}>{en ? 'Cleared' : '已清空'}</p>
    const allStrings = items.every(item => typeof item === 'string')
    if (allStrings) {
      const strs = items.map(item => String(item).trim()).filter(Boolean)
      const shortChips = strs.every(item => item.length <= 24)
      if (shortChips) {
        return (
          <div className={s.chips}>
            {strs.map((item, idx) => (
              <span key={`${item}-${idx}`} className={s.chip}>{item}</span>
            ))}
          </div>
        )
      }
      return (
        <ul className={s.dnaSubList}>
          {strs.map((item, idx) => (
            <li key={`${item}-${idx}`} className={s.dnaSubRow}>• {item}</li>
          ))}
        </ul>
      )
    }
    return (
      <ul className={s.dnaSubList}>
        {items.map((item, idx) => {
          const rec = asRecord(item)
          if (!rec) {
            return <li key={idx} className={s.dnaSubRow}>• {String(item)}</li>
          }
          const currentHabit = asString(rec.current_habit)
          const gentleShift = asString(rec.gentle_shift)
          if (currentHabit && gentleShift) {
            return (
              <li key={idx} className={s.dnaSubRow}>
                <span>{currentHabit}</span>
                <span className={s.edgeArrow}>→</span>
                <span>{gentleShift}</span>
              </li>
            )
          }
          const pattern = asString(rec.pattern)
          if (pattern) {
            const scope = asString(rec.scope)
            return (
              <li key={idx} className={s.dnaSubRow}>
                <span>• {pattern}</span>
                {scope && <span className={s.chip}>{scope}</span>}
              </li>
            )
          }
          const pairs = Object.entries(rec)
            .filter(([, v]) => v !== null && v !== undefined && String(v).trim() !== '')
            .map(([k, v]) => `${formatDnaKeyLabel(k, en, true)}：${Array.isArray(v) ? v.join('、') : String(v)}`)
          return (
            <li key={idx} className={s.dnaSubRow}>
              • {pairs.join(en ? ' · ' : '；')}
            </li>
          )
        })}
      </ul>
    )
  }
  const rec = asRecord(value)
  if (rec) {
    const entries = Object.entries(rec).filter(([, v]) => v !== null && v !== undefined && v !== '')
    if (!entries.length) return null
    return (
      <ul className={s.dnaSubList}>
        {entries.map(([subKey, subVal]) => (
          <li key={subKey} className={s.dnaSubRow}>
            <span className={s.dnaSubKey}>{formatDnaKeyLabel(subKey, en, true)}{en ? ':' : '：'}</span>
            <span>
              {Array.isArray(subVal)
                ? subVal.map(item => String(item ?? '').trim()).filter(Boolean).join(en ? ', ' : '、')
                : String(subVal)}
            </span>
          </li>
        ))}
      </ul>
    )
  }
  return null
}

function draftIcon(intent: ChatActionDraft['intent']) {
  switch (intent) {
    case 'create_note':
      return <FileText aria-hidden />
    case 'create_goal_tasks':
      return <Target aria-hidden />
    case 'add_daily_plan_items':
      return <ListChecks aria-hidden />
    case 'create_review_cards':
      return <Layers aria-hidden />
    case 'add_wrong_question':
      return <TriangleAlert aria-hidden />
    case 'import_material':
      return <BookPlus aria-hidden />
    case 'add_concept_links':
      return <Network aria-hidden />
    case 'complete_task':
      return <CheckCircle2 aria-hidden />
    case 'create_learning_roadmap':
      return <Compass aria-hidden />
    case 'manage_memories':
      return <Brain aria-hidden />
    case 'update_learner_dna':
      return <Dna aria-hidden />
    case 'update_note':
      return <FilePenLine aria-hidden />
    case 'organize_materials':
      return <FolderInput aria-hidden />
    case 'update_review_card':
      return <Layers aria-hidden />
    case 'update_wrong_question':
      return <ClipboardCheck aria-hidden />
    case 'update_task':
      return <CalendarClock aria-hidden />
    case 'update_material_distillation':
      return <FilePenLine aria-hidden />
    case 'report_question_dispute':
      return <TriangleAlert aria-hidden />
    case 'update_goal':
      return <Target aria-hidden />
    default:
      return <FileText aria-hidden />
  }
}

function confirmButtonLabel(intent: ChatActionDraft['intent'], en: boolean): string {
  const custom = (en ? CONFIRM_LABEL_EN : CONFIRM_LABEL_ZH)[intent]
  if (custom) return custom
  return en ? 'Confirm & save' : '确认写入'
}

function invalidateForIntent(qc: QueryClient, intent: ChatActionDraft['intent']) {
  void qc.invalidateQueries({ queryKey: qk.dashboard })
  void qc.invalidateQueries({ queryKey: qk.dayProgress })
  switch (intent) {
    case 'create_note':
      void qc.invalidateQueries({ queryKey: ['notes'] })
      break
    case 'create_goal_tasks':
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      break
    case 'add_daily_plan_items':
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: ['plans'] })
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      break
    case 'create_review_cards':
      void qc.invalidateQueries({ queryKey: ['anki'] })
      void qc.invalidateQueries({ queryKey: qk.reviewDue })
      void qc.invalidateQueries({ queryKey: ['review'] })
      break
    case 'add_wrong_question':
      void qc.invalidateQueries({ queryKey: qk.wrongQuestions })
      void qc.invalidateQueries({ queryKey: qk.reviewDue })
      void qc.invalidateQueries({ queryKey: ['review'] })
      break
    case 'import_material':
      void qc.invalidateQueries({ queryKey: qk.materials })
      break
    case 'add_concept_links':
      void qc.invalidateQueries({ queryKey: ['concepts'] })
      void qc.invalidateQueries({ queryKey: ['concept-graph'] })
      void qc.invalidateQueries({ queryKey: ['knowledge'] })
      void qc.invalidateQueries({ queryKey: ['learner'] })
      void qc.invalidateQueries({ queryKey: qk.masteryMap })
      break
    case 'complete_task':
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: ['plans'] })
      void qc.invalidateQueries({ queryKey: ['today'] })
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      void qc.invalidateQueries({ queryKey: ['review'] })
      break
    case 'create_learning_roadmap':
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: ['roadmap'] })
      void qc.invalidateQueries({ queryKey: ['learning-roadmap'] })
      void qc.invalidateQueries({ queryKey: ['today'] })
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      break
    case 'manage_memories':
      void qc.invalidateQueries({ queryKey: qk.memories })
      void qc.invalidateQueries({ queryKey: qk.memoryConflicts })
      void qc.invalidateQueries({ queryKey: qk.memoryCompaction })
      void qc.invalidateQueries({ queryKey: qk.memoryCandidates })
      void qc.invalidateQueries({ queryKey: qk.coreProfile })
      break
    case 'update_learner_dna':
      void qc.invalidateQueries({ queryKey: ['memory', 'learner-dna'] })
      void qc.invalidateQueries({ queryKey: ['learner-dna'] })
      void qc.invalidateQueries({ queryKey: qk.coreProfile })
      void qc.invalidateQueries({ queryKey: qk.memories })
      break
    case 'update_note':
      void qc.invalidateQueries({ queryKey: ['notes'] })
      void qc.invalidateQueries({ queryKey: ['today', 'note-diagnosis-probes'] })
      break
    case 'organize_materials':
      void qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: qk.materialSortPreferences })
      break
    case 'update_review_card':
      void qc.invalidateQueries({ queryKey: ['anki'] })
      void qc.invalidateQueries({ queryKey: qk.reviewDue })
      void qc.invalidateQueries({ queryKey: ['review'] })
      break
    case 'update_wrong_question':
      void qc.invalidateQueries({ queryKey: qk.wrongQuestions })
      void qc.invalidateQueries({ queryKey: qk.reviewDue })
      void qc.invalidateQueries({ queryKey: ['review'] })
      break
    case 'update_task':
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: ['plans'] })
      void qc.invalidateQueries({ queryKey: ['today'] })
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      break
    case 'update_material_distillation':
      void qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: ['distillation'] })
      break
    case 'report_question_dispute':
      void qc.invalidateQueries({ queryKey: qk.wrongQuestions })
      void qc.invalidateQueries({ queryKey: ['question-distillation'] })
      void qc.invalidateQueries({ queryKey: ['review'] })
      break
    case 'update_goal':
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: ['today'] })
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      break
    default:
      break
  }
}

async function decide(draft: ChatActionDraft, action: 'confirm' | 'dismiss', payload?: Record<string, unknown>) {
  return apiFetch<ChatActionDraft>(`/api/chat/action-drafts/${draft.id}/${action}`, {
    method: 'POST',
    ...(action === 'confirm' ? { body: JSON.stringify({ payload }) } : {}),
  })
}

function DraftPreview({ draft, en }: { draft: ChatActionDraft; en: boolean }) {
  const payload = (draft.payload ?? {}) as Record<string, unknown>
  const taskTypeLabel = en ? TASK_TYPE_EN : TASK_TYPE_ZH
  const noteTypeLabel = en ? NOTE_TYPE_EN : NOTE_TYPE_ZH

  if (draft.intent === 'create_note') {
    const noteTitle = asString(payload.title) || (en ? 'Untitled note' : '对话笔记')
    const content = asString(payload.content)
    const noteType = asString(payload.note_type)
    const tags = asStringList(payload.tags).slice(0, 6)
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <p className={s.previewHeading}>{noteTitle}</p>
          {noteType && noteType !== 'general' && (
            <Badge tone="ink">{noteTypeLabel[noteType] || noteType}</Badge>
          )}
        </div>
        {content && <p className={s.previewBody}>{content}</p>}
        {tags.length > 0 && (
          <div className={s.chips}>
            {tags.map(tag => (
              <span key={tag} className={s.chip}>#{tag}</span>
            ))}
          </div>
        )}
      </div>
    )
  }

  if (draft.intent === 'create_goal_tasks') {
    const goalTitle = asString(payload.goal_title)
    const goalDesc = asString(payload.goal_description)
    const existingGoalId = payload.existing_goal_id
    const tasks = asTaskItems(payload.tasks)
    const visible = tasks.slice(0, 6)
    return (
      <div className={s.preview}>
        {goalTitle && (
          <div className={s.previewTitleRow}>
            <p className={s.previewHeading}>{goalTitle}</p>
            {Boolean(existingGoalId) && (
              <Badge tone="ink">{en ? 'Existing goal' : '复用已有目标'}</Badge>
            )}
          </div>
        )}
        {goalDesc && <p className={s.previewMeta}>{goalDesc}</p>}
        {visible.length > 0 && (
          <ul className={s.itemList}>
            {visible.map((item, idx) => (
              <li key={idx} className={s.itemRow}>
                <span className={s.itemTitle}>{asString(item.title) || (en ? `Task ${idx + 1}` : `任务 ${idx + 1}`)}</span>
                <span className={s.itemMeta}>
                  {item.task_type && (
                    <span className={s.itemKind}>{taskTypeLabel[item.task_type] || item.task_type}</span>
                  )}
                  {item.planned_date && <span>{item.planned_date}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
        {tasks.length > visible.length && (
          <p className={s.moreCount}>
            {en ? `+${tasks.length - visible.length} more tasks` : `另有 ${tasks.length - visible.length} 项任务`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'add_daily_plan_items') {
    const date = asString(payload.date)
    const items = asTaskItems(payload.items)
    const visible = items.slice(0, 6)
    return (
      <div className={s.preview}>
        {date && (
          <p className={s.previewMeta}>
            {en ? `Plan date: ${date}` : `计划日期：${date}`}
          </p>
        )}
        {visible.length > 0 && (
          <ul className={s.itemList}>
            {visible.map((item, idx) => (
              <li key={idx} className={s.itemRow}>
                <span className={s.itemTitle}>{asString(item.title) || (en ? `Item ${idx + 1}` : `计划项 ${idx + 1}`)}</span>
                <span className={s.itemMeta}>
                  {item.task_type && (
                    <span className={s.itemKind}>{taskTypeLabel[item.task_type] || item.task_type}</span>
                  )}
                  {item.planned_date && item.planned_date !== date && <span>{item.planned_date}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
        {items.length > visible.length && (
          <p className={s.moreCount}>
            {en ? `+${items.length - visible.length} more items` : `另有 ${items.length - visible.length} 项计划`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'create_review_cards') {
    const cards = asReviewCards(payload.cards)
    const visible = cards.slice(0, 4)
    return (
      <div className={s.preview}>
        <p className={s.previewMeta}>
          {en ? `${cards.length} review card${cards.length === 1 ? '' : 's'}` : `共 ${cards.length} 张复习卡`}
        </p>
        {visible.length > 0 && (
          <ul className={s.cardList}>
            {visible.map((card, idx) => {
              const tags = asStringList(card.tags)
              return (
                <li key={idx} className={s.qaItem}>
                  <div className={s.qaRow}>
                    <span className={s.qaLabel}>{en ? 'Front' : '正面'}</span>
                    <span className={s.qaValue}>{card.front || '—'}</span>
                  </div>
                  <div className={s.qaRow}>
                    <span className={s.qaLabel}>{en ? 'Back' : '背面'}</span>
                    <span className={s.qaBack}>{card.back || '—'}</span>
                  </div>
                  {tags.length > 0 && (
                    <div className={s.chips}>
                      {tags.map(tag => <span key={tag} className={s.chip}>#{tag}</span>)}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        )}
        {cards.length > visible.length && (
          <p className={s.moreCount}>
            {en ? `+${cards.length - visible.length} more cards` : `另有 ${cards.length - visible.length} 张复习卡`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'add_wrong_question') {
    const content = asString(payload.content)
    const answer = asString(payload.answer)
    const explanation = asString(payload.explanation)
    const knowledgePoint = asString(payload.knowledge_point)
    return (
      <div className={s.preview}>
        {knowledgePoint && (
          <div className={s.previewTitleRow}>
            <Badge tone="evidence">{knowledgePoint}</Badge>
          </div>
        )}
        <div className={s.wqBlock}>
          {content && (
            <div className={s.wqSection}>
              <span className={s.wqLabel}>{en ? 'Question' : '题目'}</span>
              <p className={s.wqText}>{content}</p>
            </div>
          )}
          {answer && (
            <div className={s.wqSection}>
              <span className={s.wqLabel}>{en ? 'Answer' : '参考答案'}</span>
              <p className={s.wqMuted}>{answer}</p>
            </div>
          )}
          {explanation && (
            <div className={s.wqSection}>
              <span className={s.wqLabel}>{en ? 'Explanation' : '解析与错因'}</span>
              <p className={s.wqMuted}>{explanation}</p>
            </div>
          )}
        </div>
      </div>
    )
  }

  if (draft.intent === 'import_material') {
    const mode = asString(payload.mode) === 'url' ? 'url' : 'markdown'
    const materialTitle = asString(payload.title) || (en ? 'Untitled material' : '未命名资料')
    const folderPath = asString(payload.folder_path)
    const url = asString(payload.url) || asString(payload.source_url)
    const content = asString(payload.content)
    const modeLabel = mode === 'url'
      ? (en ? 'Offline web clip' : '网址图文离线剪藏')
      : (en ? 'Markdown handout' : '讲义整理入库')
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <Badge tone="ink">{modeLabel}</Badge>
          {folderPath && (
            <Badge tone="neutral" icon={<Folder size={11} aria-hidden />}>
              {folderPath}
            </Badge>
          )}
        </div>
        <p className={s.previewHeading}>{materialTitle}</p>
        {url && (
          <div className={s.previewUrl}>
            <Globe size={12} aria-hidden />
            <span className={s.previewUrlText}>{url}</span>
          </div>
        )}
        {content && <p className={s.previewBody}>{content}</p>}
      </div>
    )
  }

  if (draft.intent === 'add_concept_links') {
    const concepts = asConceptItems(payload.concepts)
    const edges = asConceptEdges(payload.edges)
    const visibleConcepts = concepts.slice(0, 6)
    const visibleEdges = edges.slice(0, 6)
    const relLabel = en ? RELATION_TYPE_EN : RELATION_TYPE_ZH
    return (
      <div className={s.preview}>
        <p className={s.previewMeta}>
          {en
            ? `${concepts.length} concept${concepts.length === 1 ? '' : 's'} · ${edges.length} link${edges.length === 1 ? '' : 's'}`
            : `共 ${concepts.length} 个概念${edges.length > 0 ? ` · ${edges.length} 条关系` : ''}`}
        </p>
        {visibleConcepts.length > 0 && (
          <ul className={s.conceptList}>
            {visibleConcepts.map((concept, idx) => (
              <li key={`${concept.name}-${idx}`} className={s.conceptRow}>
                <div className={s.conceptHead}>
                  <Badge tone="ink">{concept.name}</Badge>
                  {concept.domain && <span className={s.chip}>{concept.domain}</span>}
                </div>
                {concept.summary && <p className={s.conceptSummary}>{concept.summary}</p>}
              </li>
            ))}
          </ul>
        )}
        {concepts.length > visibleConcepts.length && (
          <p className={s.moreCount}>
            {en
              ? `+${concepts.length - visibleConcepts.length} more concepts`
              : `另有 ${concepts.length - visibleConcepts.length} 个概念`}
          </p>
        )}
        {visibleEdges.length > 0 && (
          <ul className={s.edgeList}>
            {visibleEdges.map((edge, idx) => (
              <li key={`${edge.source}-${edge.target}-${idx}`} className={s.edgeRow}>
                <span className={s.edgeEndpoints}>
                  <span className={s.edgeNode}>{edge.source}</span>
                  <span className={s.edgeArrow} aria-hidden>→</span>
                  <span className={s.edgeNode}>{edge.target}</span>
                </span>
                <span className={s.itemKind}>
                  {relLabel[edge.relation_type] || edge.relation_type}
                </span>
                {edge.note && <span className={s.edgeNote}>{edge.note}</span>}
              </li>
            ))}
          </ul>
        )}
        {edges.length > visibleEdges.length && (
          <p className={s.moreCount}>
            {en
              ? `+${edges.length - visibleEdges.length} more links`
              : `另有 ${edges.length - visibleEdges.length} 条关系`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'complete_task') {
    const taskTitle = asString(payload.title) || (en ? 'Learning task' : '学习任务')
    const note = asString(payload.note)
    return (
      <div className={s.preview}>
        <div className={s.taskCompleteRow}>
          <CheckCircle2 size={15} className={s.taskCompleteIcon} aria-hidden />
          <p className={s.previewHeading}>{taskTitle}</p>
        </div>
        {note && (
          <p className={s.previewBody}>
            {en ? `Note: ${note}` : `完成备注：${note}`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'create_learning_roadmap') {
    const goalTitle = asString(payload.goal_title) || (en ? 'Learning roadmap' : '新建学习路线')
    const goalDesc = asString(payload.goal_description)
    const stages = asRoadmapStages(payload.stages)
    const totalNodes = stages.reduce((sum, stage) => sum + stage.nodes.length, 0)
    const visibleStages = stages.slice(0, 6)
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <p className={s.previewHeading}>{goalTitle}</p>
          {stages.length > 0 && (
            <Badge tone="ink">
              {en
                ? `${stages.length} stages · ${totalNodes} nodes`
                : `${stages.length} 个阶段 · ${totalNodes} 个节点`}
            </Badge>
          )}
        </div>
        {goalDesc && <p className={s.previewMeta}>{goalDesc}</p>}
        {visibleStages.length > 0 && (
          <ol className={s.stageList}>
            {visibleStages.map((stage, idx) => {
              const visibleNodes = stage.nodes.slice(0, 4)
              return (
                <li key={`${stage.title}-${idx}`} className={s.stageItem}>
                  <div className={s.stageHead}>
                    <span className={s.stageTitle}>
                      {en
                        ? `Stage ${idx + 1}: ${stage.title} (${stage.nodes.length} nodes)`
                        : `阶段 ${idx + 1}：${stage.title}（${stage.nodes.length} 个节点）`}
                    </span>
                  </div>
                  {visibleNodes.length > 0 && (
                    <div className={s.stageNodes}>
                      {visibleNodes.map((node, nIdx) => (
                        <span key={`${node.title}-${nIdx}`} className={s.stageNodeChip}>
                          {node.title}
                        </span>
                      ))}
                      {stage.nodes.length > visibleNodes.length && (
                        <span className={s.stageNodeMore}>
                          +{stage.nodes.length - visibleNodes.length}
                        </span>
                      )}
                    </div>
                  )}
                </li>
              )
            })}
          </ol>
        )}
      </div>
    )
  }

  if (draft.intent === 'manage_memories') {
    const summary = asString(payload.summary)
    const operations = asMemoryOperations(payload.operations)
    const visible = operations.slice(0, 6)
    const catLabels = en ? MEMORY_CATEGORY_EN : MEMORY_CATEGORY_ZH
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          {summary && <p className={s.previewHeading}>{summary}</p>}
          {operations.length > 0 && (
            <Badge tone="ink">
              {en
                ? `${operations.length} operation${operations.length === 1 ? '' : 's'}`
                : `共 ${operations.length} 项操作`}
            </Badge>
          )}
        </div>
        {visible.length > 0 && (
          <ul className={s.opList}>
            {visible.map((item, idx) => {
              const meta = MEMORY_OP_META[item.op] ?? { zh: item.op, en: item.op, tone: 'neutral' as BadgeTone }
              const hasDiff = Boolean(item.current_value && item.memory_value)
              return (
                <li key={`${item.op}-${item.memory_id ?? item.proposal_id ?? idx}`} className={s.opRow}>
                  <div className={s.opHead}>
                    <Badge tone={meta.tone}>{en ? meta.en : meta.zh}</Badge>
                    {item.category && (
                      <span className={s.chip}>{catLabels[item.category] || item.category}</span>
                    )}
                    {item.memory_id !== undefined && (
                      <span className={s.opMeta}>#{item.memory_id}</span>
                    )}
                  </div>
                  {hasDiff ? (
                    <div className={s.diffBox}>
                      <div className={s.diffLine}>
                        <span className={`${s.diffTag} ${s.diffTagBefore}`}>{en ? 'Before' : '原内容'}</span>
                        <span className={s.diffBefore}>{item.current_value}</span>
                      </div>
                      <div className={s.diffLine}>
                        <span className={`${s.diffTag} ${s.diffTagAfter}`}>{en ? 'After' : '新内容'}</span>
                        <span className={s.diffAfter}>{item.memory_value}</span>
                      </div>
                    </div>
                  ) : (item.memory_value || item.current_value) ? (
                    <p className={s.opValue}>{item.memory_value || item.current_value}</p>
                  ) : null}
                  {item.reason && (
                    <p className={s.opReason}>
                      {en ? `Reason: ${item.reason}` : `原因：${item.reason}`}
                    </p>
                  )}
                </li>
              )
            })}
          </ul>
        )}
        {operations.length > visible.length && (
          <p className={s.moreCount}>
            {en
              ? `+${operations.length - visible.length} more operations`
              : `另有 ${operations.length - visible.length} 项操作`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'update_learner_dna') {
    const mode = asString(payload.mode) === 'refresh' ? 'refresh' : 'patch'
    const reason = asString(payload.reason)
    const patchObj = asRecord(payload.patch)
    const patchEntries = patchObj
      ? Object.entries(patchObj).filter(([, v]) => v !== undefined && v !== null && v !== '')
      : []

    if (mode === 'refresh') {
      return (
        <div className={s.preview}>
          <div className={s.dnaRefreshBox}>
            <span className={s.dnaRefreshIcon} aria-hidden>
              <RefreshCw />
            </span>
            <div className={s.dnaRefreshBody}>
              <p className={s.previewHeading}>
                {en
                  ? 'Re-distill Learner DNA (previous versions kept for instant revert)'
                  : '重新提纯学习 DNA（保留历史版本可随时回退）'}
              </p>
              {reason && <p className={s.previewMeta}>{reason}</p>}
            </div>
          </div>
        </div>
      )
    }

    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <Badge tone="ink">{en ? 'Targeted update' : '局部修订'}</Badge>
          {patchEntries.length > 0 && (
            <span className={s.opMeta}>
              {en
                ? `${patchEntries.length} field${patchEntries.length === 1 ? '' : 's'}`
                : `${patchEntries.length} 项字段`}
            </span>
          )}
        </div>
        {reason && <p className={s.previewMeta}>{reason}</p>}
        {patchEntries.length > 0 && (
          <ul className={s.dnaFieldList}>
            {patchEntries.map(([fieldKey, fieldValue]) => (
              <li key={fieldKey} className={s.dnaFieldRow}>
                <span className={s.dnaFieldLabel}>{formatDnaKeyLabel(fieldKey, en)}</span>
                {renderDnaPatchValue(fieldValue, en)}
              </li>
            ))}
          </ul>
        )}
        <p className={s.calmNote}>
          <ShieldCheck aria-hidden />
          <span>
            {en
              ? 'Version history is preserved so you can revert anytime on the DNA page.'
              : '保留历史版本快照，随时可在学习 DNA 页一键回退'}
          </span>
        </p>
      </div>
    )
  }

  if (draft.intent === 'update_note') {
    const noteId = payload.note_id
    const noteTitle =
      asString(payload.title) ||
      (noteId !== undefined && String(noteId).trim()
        ? (en ? `Note #${noteId}` : `笔记 #${noteId}`)
        : (en ? 'Existing note' : '已有笔记'))
    const mode = asString(payload.mode) === 'append' ? 'append' : 'replace'
    const content = asString(payload.content)
    const tags = asStringList(payload.tags).slice(0, 6)
    const reason = asString(payload.reason)
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <p className={s.previewHeading}>{noteTitle}</p>
          <Badge tone={mode === 'append' ? 'evidence' : 'ink'}>
            {mode === 'append'
              ? (en ? 'Append' : '末尾追加')
              : (en ? 'Replace' : '覆盖更新')}
          </Badge>
        </div>
        {reason && <p className={s.previewMeta}>{reason}</p>}
        {content && <p className={s.previewBody}>{content}</p>}
        {tags.length > 0 && (
          <div className={s.chips}>
            {tags.map(tag => (
              <span key={tag} className={s.chip}>#{tag}</span>
            ))}
          </div>
        )}
      </div>
    )
  }

  if (draft.intent === 'organize_materials') {
    const summary = asString(payload.summary)
    const moves = asMaterialMoves(payload.moves)
    const visible = moves.slice(0, 6)
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          {summary && <p className={s.previewHeading}>{summary}</p>}
          {moves.length > 0 && (
            <Badge tone="ink">
              {en
                ? `${moves.length} material${moves.length === 1 ? '' : 's'}`
                : `共 ${moves.length} 份资料`}
            </Badge>
          )}
        </div>
        {visible.length > 0 && (
          <ul className={s.moveList}>
            {visible.map((move, idx) => {
              const fromLabel =
                move.current_title ||
                (move.material_id !== '' ? (en ? `Material #${move.material_id}` : `资料 #${move.material_id}`) : (en ? 'Material' : '资料'))
              return (
                <li key={`${move.material_id || idx}-${idx}`} className={s.moveRow}>
                  <span className={s.moveFrom}>{fromLabel}</span>
                  <ArrowRight size={12} className={s.moveArrow} aria-hidden />
                  <span className={s.moveTo}>
                    {move.target_folder && (
                      <span className={s.moveFolder}>
                        <Folder size={11} aria-hidden />
                        {move.target_folder}
                      </span>
                    )}
                    {move.new_name && (
                      <span>{move.target_folder ? `/ ${move.new_name}` : move.new_name}</span>
                    )}
                  </span>
                </li>
              )
            })}
          </ul>
        )}
        {moves.length > visible.length && (
          <p className={s.moreCount}>
            {en
              ? `+${moves.length - visible.length} more moves`
              : `另有 ${moves.length - visible.length} 份资料`}
          </p>
        )}
        <p className={s.calmNote}>
          <ShieldCheck aria-hidden />
          <span>
            {en
              ? 'Only updates folder & title — original content and study history stay intact.'
              : '仅调整资料目录与名称，原始内容与学习记录完整保留'}
          </span>
        </p>
      </div>
    )
  }

  if (draft.intent === 'update_review_card') {
    const cardId = payload.card_id
    const cardIdText = cardId !== undefined && cardId !== null ? String(cardId).trim() : ''
    const front = asString(payload.front)
    const back = asString(payload.back)
    const hint = asString(payload.hint)
    const deck = asString(payload.deck)
    const reason = asString(payload.reason)
    return (
      <div className={s.preview}>
        {(deck || cardIdText) && (
          <div className={s.previewTitleRow}>
            {deck && <Badge tone="ink">{deck}</Badge>}
            {cardIdText && <span className={s.opMeta}>#{cardIdText}</span>}
          </div>
        )}
        {reason && <p className={s.previewMeta}>{reason}</p>}
        {(front || back || hint) && (
          <div className={s.qaItem}>
            {front && (
              <div className={s.qaRow}>
                <span className={s.qaLabel}>{en ? 'Front' : '正面'}</span>
                <span className={s.qaValue}>{front}</span>
              </div>
            )}
            {back && (
              <div className={s.qaRow}>
                <span className={s.qaLabel}>{en ? 'Back' : '背面'}</span>
                <span className={s.qaBack}>{back}</span>
              </div>
            )}
            {hint && (
              <div className={s.qaRow}>
                <span className={s.qaLabel}>{en ? 'Hint' : '提示'}</span>
                <span className={s.qaBack}>{hint}</span>
              </div>
            )}
          </div>
        )}
        <p className={s.calmNote}>
          <ShieldCheck aria-hidden />
          <span>
            {en
              ? 'Updates card content only — review progress & history stay intact.'
              : '仅修订卡片内容，保留原有复习进度与记录'}
          </span>
        </p>
      </div>
    )
  }

  if (draft.intent === 'update_wrong_question') {
    const wqId = payload.wrong_question_id
    const wqIdText = wqId !== undefined && wqId !== null ? String(wqId).trim() : ''
    const errorReason = asString(payload.error_reason)
    const analysis = asString(payload.analysis)
    const notes = asString(payload.notes)
    const tags = asStringList(payload.tags).slice(0, 6)
    const rawMastery = asString(payload.mastery_status)
    const masteryMeta = rawMastery
      ? (MASTERY_STATUS_META[rawMastery.toLowerCase()] ?? { zh: rawMastery, en: rawMastery, tone: 'neutral' as BadgeTone })
      : null
    return (
      <div className={s.preview}>
        {(masteryMeta || wqIdText) && (
          <div className={s.previewTitleRow}>
            {masteryMeta && (
              <Badge tone={masteryMeta.tone}>
                {en ? masteryMeta.en : masteryMeta.zh}
              </Badge>
            )}
            {wqIdText && <span className={s.opMeta}>#{wqIdText}</span>}
          </div>
        )}
        {(errorReason || analysis || notes) && (
          <div className={s.wqBlock}>
            {errorReason && (
              <div className={s.wqSection}>
                <span className={s.wqLabel}>{en ? 'Error reason' : '错因归类'}</span>
                <p className={s.wqText}>{errorReason}</p>
              </div>
            )}
            {analysis && (
              <div className={s.wqSection}>
                <span className={s.wqLabel}>{en ? 'Analysis' : '复盘分析'}</span>
                <p className={s.wqMuted}>{analysis}</p>
              </div>
            )}
            {notes && (
              <div className={s.wqSection}>
                <span className={s.wqLabel}>{en ? 'Notes' : '补充笔记'}</span>
                <p className={s.wqMuted}>{notes}</p>
              </div>
            )}
          </div>
        )}
        {tags.length > 0 && (
          <div className={s.chips}>
            {tags.map(tag => (
              <span key={tag} className={s.chip}>#{tag}</span>
            ))}
          </div>
        )}
        <p className={s.calmNote}>
          <ShieldCheck aria-hidden />
          <span>
            {en
              ? 'Adds reflection analysis only — past quiz scores remain unchanged.'
              : '仅补充复盘分析，不改动历史测验成绩'}
          </span>
        </p>
      </div>
    )
  }

  if (draft.intent === 'update_task') {
    const reason = asString(payload.reason)
    const rawTasks = Array.isArray(payload.tasks)
      ? payload.tasks.filter((t): t is Record<string, unknown> => Boolean(t && typeof t === 'object'))
      : []

    if (rawTasks.length > 0) {
      const visible = rawTasks.slice(0, 10)
      return (
        <div className={s.preview}>
          <p className={s.previewMeta}>
            {en
              ? `Reschedule / update ${rawTasks.length} tasks and sync daily plans`
              : `批量调整 ${rawTasks.length} 项学习任务（确认后自动同步每日计划）`}
          </p>
          <ul className={s.itemList}>
            {visible.map((item, idx) => {
              const tid = item.task_id
              const itemTitle =
                asString(item.title) ||
                asString(item.current_title) ||
                (tid !== undefined && String(tid).trim()
                  ? (en ? `Task #${tid}` : `任务 #${tid}`)
                  : (en ? `Task ${idx + 1}` : `任务 ${idx + 1}`))
              const fromDate = asString(item.from_date)
              const targetDate = asString(item.planned_date) || asString(item.due_date)
              const itemPriority = asString(item.priority)
              const pMeta = itemPriority
                ? (PRIORITY_META[itemPriority.toLowerCase()] ?? { zh: itemPriority, en: itemPriority, tone: 'neutral' as BadgeTone })
                : null
              const estMin = asNonNegativeInt(item.estimated_minutes)
              return (
                <li key={idx} className={s.itemRow}>
                  <span className={s.itemTitle}>{itemTitle}</span>
                  <span className={s.itemMeta}>
                    {pMeta && (
                      <Badge tone={pMeta.tone}>
                        {en ? pMeta.en : pMeta.zh}
                      </Badge>
                    )}
                    {targetDate && (
                      <span className={s.metaPill}>
                        <Calendar size={11} aria-hidden />
                        {fromDate && fromDate !== targetDate ? `${fromDate} → ${targetDate}` : targetDate}
                      </span>
                    )}
                    {estMin > 0 && (
                      <span className={s.metaPill}>
                        <Clock size={11} aria-hidden />
                        {en ? `${estMin}m` : `${estMin}分`}
                      </span>
                    )}
                  </span>
                </li>
              )
            })}
          </ul>
          {rawTasks.length > visible.length && (
            <p className={s.moreCount}>
              {en ? `+${rawTasks.length - visible.length} more tasks` : `另有 ${rawTasks.length - visible.length} 项任务`}
            </p>
          )}
          {reason && <p className={s.previewMeta}>{reason}</p>}
        </div>
      )
    }

    const taskId = payload.task_id
    const taskTitle =
      asString(payload.title) ||
      asString(payload.current_title) ||
      (taskId !== undefined && String(taskId).trim()
        ? (en ? `Task #${taskId}` : `任务 #${taskId}`)
        : (en ? 'Learning task' : '学习任务'))
    const fromDate = asString(payload.from_date)
    const plannedDate = asString(payload.planned_date)
    const dueDate = asString(payload.due_date)
    const dateLabel = plannedDate
      ? (fromDate && fromDate !== plannedDate
        ? (en ? `Plan ${fromDate} → ${plannedDate}` : `计划日期 ${fromDate} → ${plannedDate}`)
        : (en ? `Plan ${plannedDate}` : `计划日期 ${plannedDate}`))
      : dueDate
        ? (en ? `Due ${dueDate}` : `截止 ${dueDate}`)
        : ''
    const rawPriority = asString(payload.priority)
    const priorityMeta = rawPriority
      ? (PRIORITY_META[rawPriority.toLowerCase()] ?? { zh: rawPriority, en: rawPriority, tone: 'neutral' as BadgeTone })
      : null
    const estimatedMinutes = asNonNegativeInt(payload.estimated_minutes)
    const description = asString(payload.description)
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <p className={s.previewHeading}>{taskTitle}</p>
          {priorityMeta && (
            <Badge tone={priorityMeta.tone}>
              {en ? priorityMeta.en : priorityMeta.zh}
            </Badge>
          )}
        </div>
        {(dateLabel || estimatedMinutes > 0) && (
          <div className={s.taskMetaRow}>
            {dateLabel && (
              <span className={s.metaPill}>
                <Calendar size={11} aria-hidden />
                {dateLabel}
              </span>
            )}
            {estimatedMinutes > 0 && (
              <span className={s.metaPill}>
                <Clock size={11} aria-hidden />
                {en ? `Est. ${estimatedMinutes} min` : `预计 ${estimatedMinutes} 分钟`}
              </span>
            )}
          </div>
        )}
        {description && <p className={s.previewBody}>{description}</p>}
        {reason && <p className={s.previewMeta}>{reason}</p>}
      </div>
    )
  }

  if (draft.intent === 'update_material_distillation') {
    const action = asString(payload.action) || 'edit'
    const materialId = payload.material_id
    const chapterId = payload.chapter_id
    const summaryIndex = asString(payload.summary_index)
    const conceptUpdates = Array.isArray(payload.concept_updates) ? payload.concept_updates : []
    const removedTitles = asStringList(payload.remove_concept_titles)
    const reason = asString(payload.reason)
    const actionLabel =
      action === 'revert'
        ? (en ? 'Revert to previous snapshot' : '回退到上一版蒸馏快照')
        : action === 'redistill'
          ? (en ? 'Re-distill this chapter/material' : '按需重新蒸馏该章/资料')
          : (en ? 'Edit & lock as human-confirmed' : '修订知识卡并锁定防自动覆盖')
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <p className={s.previewHeading}>{actionLabel}</p>
          <Badge tone={action === 'redistill' ? 'warning' : 'evidence'}>
            {chapterId != null
              ? (en ? `Material #${materialId} · Ch #${chapterId}` : `资料 #${materialId} · 章节 #${chapterId}`)
              : (en ? `Material #${materialId}` : `资料 #${materialId}`)}
          </Badge>
        </div>
        {summaryIndex && <p className={s.previewBody}>{summaryIndex}</p>}
        {conceptUpdates.length > 0 && (
          <p className={s.previewMeta}>
            {en
              ? `Updating ${conceptUpdates.length} concept card(s)`
              : `将更新/补充 ${conceptUpdates.length} 张概念知识卡`}
          </p>
        )}
        {removedTitles.length > 0 && (
          <p className={s.previewMeta}>
            {en
              ? `Removing: ${removedTitles.join(', ')}`
              : `移出概念：${removedTitles.join('、')}`}
          </p>
        )}
        {reason && <p className={s.previewMeta}>{reason}</p>}
        <p className={s.calmNote}>
          <ShieldCheck aria-hidden />
          <span>
            {en
              ? 'Manual edits are locked against silent overwrites and can be reverted anytime.'
              : '人工确认版不会被后台静默覆盖，且自动保留上一版快照可随时回退'}
          </span>
        </p>
      </div>
    )
  }

  if (draft.intent === 'report_question_dispute') {
    const sourceId = payload.question_source_id
    const reasonCode = asString(payload.reason_code) || 'wrong_answer'
    const note = asString(payload.note)
    const correctedAnswer = asString(payload.corrected_answer)
    const alternativeSolution = asString(payload.alternative_solution)
    const reasonMapZh: Record<string, string> = {
      wrong_answer: '答案有误',
      ambiguous_stem: '题干歧义/残缺',
      missing_image: '配图缺失',
      out_of_scope: '超纲/不适用',
      solution_error: '解析有误',
      other: '其他问题',
    }
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <p className={s.previewHeading}>
            {en ? `Question source #${sourceId}` : `题源 #${sourceId} 纠错标记`}
          </p>
          <Badge tone="warning">{en ? reasonCode : (reasonMapZh[reasonCode] || reasonCode)}</Badge>
        </div>
        {note && <p className={s.previewBody}>{note}</p>}
        {correctedAnswer && (
          <p className={s.previewMeta}>
            {en ? `Corrected answer: ${correctedAnswer}` : `修正答案：${correctedAnswer}`}
          </p>
        )}
        {alternativeSolution && (
          <p className={s.previewMeta}>
            {en ? `Alternative solution: ${alternativeSolution}` : `补充有效新解法：${alternativeSolution}`}
          </p>
        )}
        <p className={s.calmNote}>
          <ShieldCheck aria-hidden />
          <span>
            {en
              ? 'Isolates flawed analysis & retracts linked mistakes without erasing quiz history.'
              : '将隔离问题解析并撤回受污染错题，绝不删除历史测验流水'}
          </span>
        </p>
      </div>
    )
  }

  if (draft.intent === 'update_goal') {
    const goalId = payload.goal_id
    const goalTitle =
      asString(payload.title) ||
      (goalId !== undefined && String(goalId).trim()
        ? (en ? `Goal #${goalId}` : `学习目标 #${goalId}`)
        : (en ? 'Learning goal' : '学习目标'))
    const deadline = asString(payload.deadline)
    const goalStatus = asString(payload.status)
    const targetLevel = asString(payload.target_level)
    const description = asString(payload.description)
    const reason = asString(payload.reason)
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <p className={s.previewHeading}>{goalTitle}</p>
          {goalStatus && <Badge tone="evidence">{goalStatus}</Badge>}
        </div>
        {(deadline || targetLevel) && (
          <div className={s.metaRow}>
            {deadline && (
              <span className={s.metaPill}>
                <Calendar size={11} aria-hidden />
                {en ? `Deadline ${deadline}` : `截止 ${deadline}`}
              </span>
            )}
            {targetLevel && (
              <span className={s.metaPill}>
                <Target size={11} aria-hidden />
                {targetLevel}
              </span>
            )}
          </div>
        )}
        {description && <p className={s.previewBody}>{description}</p>}
        {reason && <p className={s.previewMeta}>{reason}</p>}
      </div>
    )
  }

  return (
    <div className={s.preview}>
      <p className={s.previewMeta}>
        {en ? 'Review this draft before saving.' : '请核对草案内容后再确认写入。'}
      </p>
    </div>
  )
}

function resolveMaterialRoute(materialId: number | null, rawRoute: string): string {
  if (materialId) return `/materials?id=${materialId}`
  const match = rawRoute.match(/^\/materials\/(\d+)$/)
  if (match) return `/materials?id=${match[1]}`
  if (rawRoute.startsWith('/materials')) return rawRoute
  return '/materials'
}

function resolveNoteRoute(noteId: string | number | null | undefined, rawRoute: string): string {
  const idStr = noteId !== undefined && noteId !== null ? String(noteId).trim() : ''
  if (idStr) return `/notes?noteId=${encodeURIComponent(idStr)}`
  const match = rawRoute.match(/^\/notes\/([^/?#]+)$/)
  if (match) return `/notes?noteId=${encodeURIComponent(match[1])}`
  if (rawRoute.startsWith('/notes')) return rawRoute
  return '/notes'
}

function DraftConfirmedResult({ draft, en }: { draft: ChatActionDraft; en: boolean }) {
  if (draft.status !== 'confirmed') return null
  const result = asRecord(draft.result)
  const created = asRecord(result?.created)

  if (draft.intent === 'import_material') {
    const material = asRecord(created?.material)
    const materialId = asPositiveInt(material?.id)
    const localizedImageCount = asNonNegativeInt(material?.localized_image_count)
    const targetPath = resolveMaterialRoute(materialId, asString(result?.route))
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Imported into Materials' : '已收入资料库'}
          </span>
          {localizedImageCount > 0 && (
            <Badge tone="success" icon={<ImageIcon size={11} aria-hidden />}>
              {en
                ? `${localizedImageCount} images saved offline`
                : `已离线保存 ${localizedImageCount} 张配图`}
            </Badge>
          )}
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp(targetPath)}
        >
          {en ? 'Open material' : '打开资料'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'add_concept_links') {
    const createdConcepts = Array.isArray(created?.concepts)
      ? created.concepts.length
      : asConceptItems((draft.payload ?? {}).concepts).length
    const createdEdges = Array.isArray(created?.edges)
      ? created.edges.length
      : asConceptEdges((draft.payload ?? {}).edges).length
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en
              ? `Added to Knowledge Graph: ${createdConcepts} concepts, ${createdEdges} links`
              : `已写入知识星图：${createdConcepts} 个概念 · ${createdEdges} 条关系`}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp('/graph')}
        >
          {en ? 'Open Knowledge Graph' : '前往知识星图'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'complete_task') {
    const dayProgress = asRecord(result?.day_progress)
    const dayDone = asNonNegativeInt(dayProgress?.done)
    const dayTotal = asNonNegativeInt(dayProgress?.total)
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Marked completed' : '已标记完成'}
          </span>
          {dayTotal > 0 && (
            <Badge tone="success">
              {en ? `Today ${dayDone}/${dayTotal}` : `今日进度 ${dayDone}/${dayTotal}`}
            </Badge>
          )}
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp('/today')}
        >
          {en ? 'View Today' : '查看今日计划'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'create_learning_roadmap') {
    const goal = asRecord(created?.goal)
    const goalId = asPositiveInt(goal?.id)
    const stageCount = asNonNegativeInt(created?.stage_count)
    const nodeCount = asNonNegativeInt(created?.node_count)
    const previewPath =
      asString(created?.preview_path) ||
      asString(result?.route) ||
      (goalId ? `/roadmap?goal_id=${goalId}` : '/roadmap')
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Learning roadmap created' : '学习路线已创建'}
          </span>
          {stageCount > 0 && (
            <Badge tone="success">
              {en
                ? `${stageCount} stages · ${nodeCount} nodes`
                : `${stageCount} 阶段 · ${nodeCount} 节点`}
            </Badge>
          )}
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp(previewPath)}
        >
          {en ? 'Open roadmap' : '前往路线画布'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'manage_memories') {
    const appliedCount =
      asNonNegativeInt(result?.applied_count) ||
      asNonNegativeInt(created?.applied_count) ||
      asMemoryOperations((draft.payload ?? {}).operations).length
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {appliedCount > 0
              ? (en
                ? `Applied ${appliedCount} memory update${appliedCount === 1 ? '' : 's'}`
                : `已完成 ${appliedCount} 项记忆操作`)
              : (en ? 'Memory updated' : '记忆已更新')}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp('/memory')}
        >
          {en ? 'Open Memory' : '前往长期记忆'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'update_learner_dna') {
    const mode = asString((draft.payload ?? {}).mode) === 'refresh' ? 'refresh' : 'patch'
    const version = asPositiveInt(result?.version) ?? asPositiveInt(created?.version)
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {mode === 'refresh'
              ? (en ? 'DNA refresh queued in background' : '已加入后台重新提纯队列')
              : (en ? 'Learner DNA updated' : '学习 DNA 已更新')}
          </span>
          {version && <Badge tone="success">v{version}</Badge>}
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp('/dna')}
        >
          {en ? 'Open Learner DNA' : '查看学习 DNA'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'update_note') {
    const note = asRecord(created?.note) ?? asRecord(result?.note)
    const noteId = note?.id ?? (draft.payload ?? {}).note_id
    const targetPath = resolveNoteRoute(
      typeof noteId === 'number' || typeof noteId === 'string' ? noteId : null,
      asString(result?.route),
    )
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Note updated' : '笔记已更新'}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp(targetPath)}
        >
          {en ? 'Open note' : '打开笔记'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'organize_materials') {
    const moves = asMaterialMoves((draft.payload ?? {}).moves)
    const movedCount =
      asNonNegativeInt(result?.moved_count) ||
      asNonNegativeInt(created?.moved_count) ||
      moves.length
    const singleMaterialId =
      moves.length === 1 ? asPositiveInt(moves[0].material_id) : null
    const targetPath = resolveMaterialRoute(singleMaterialId, asString(result?.route))
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {movedCount > 0
              ? (en
                ? `Organized ${movedCount} material${movedCount === 1 ? '' : 's'}`
                : `已整理 ${movedCount} 份资料目录`)
              : (en ? 'Materials organized' : '资料目录已整理')}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp(targetPath)}
        >
          {en ? 'Open Materials' : '前往资料库'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'update_review_card') {
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Review card updated' : '复习卡内容已修订'}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp('/review')}
        >
          {en ? 'Open Review' : '前往复习'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'update_wrong_question') {
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Mistake analysis saved' : '错题复盘已补充'}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp('/wrong-questions')}
        >
          {en ? 'Open Mistakes' : '查看错题本'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'update_task') {
    const updatedCount = asNonNegativeInt(draft.result?.updated_count)
    const batchTasks = Array.isArray(draft.payload?.tasks) ? draft.payload.tasks.length : 0
    const isBatch = updatedCount > 1 || batchTasks > 1
    const route = asString(draft.result?.route) || (isBatch ? '/plans' : '/today')
    const targetRoute = route === '/plans' ? '/plans' : '/today'
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {isBatch
              ? (en
                ? `${updatedCount || batchTasks} learning tasks rescheduled`
                : `已调整 ${updatedCount || batchTasks} 项学习任务并同步计划`)
              : (en ? 'Learning task updated' : '学习任务已调整')}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp(targetRoute)}
        >
          {targetRoute === '/plans'
            ? (en ? 'View Plans' : '查看学习计划')
            : (en ? 'View Today' : '查看今日计划')}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'update_material_distillation') {
    const mid = (draft.result?.material_id ?? draft.payload?.material_id) as number | string | undefined
    const route = mid ? `/materials/${mid}` : '/materials'
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Material distillation updated & protected' : '资料蒸馏已更新并锁定保护'}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp(route)}
        >
          {en ? 'Open Material' : '查看资料'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'report_question_dispute') {
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Question dispute recorded' : '已记录争议题纠错并隔离污染'}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp('/wrong-questions')}
        >
          {en ? 'Open Mistakes' : '查看错题本'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  if (draft.intent === 'update_goal') {
    return (
      <div className={s.confirmedBanner}>
        <div className={s.confirmedMeta}>
          <span className={s.confirmedText}>
            <Check size={13} aria-hidden />
            {en ? 'Learning goal updated' : '学习目标已调整'}
          </span>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className={s.confirmedLinkBtn}
          onClick={() => navigateApp('/goals')}
        >
          {en ? 'View Goals' : '查看学习目标'}
          <ArrowUpRight size={13} aria-hidden />
        </Button>
      </div>
    )
  }

  return null
}

function UpdateNoteDraftDialog({
  payload,
  busy,
  en,
  onChange,
  onConfirm,
  onCancel,
}: {
  payload: Record<string, unknown>
  busy: boolean
  en: boolean
  onChange: (next: Record<string, unknown>) => void
  onConfirm: (cleaned: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const title = typeof payload.title === 'string' ? payload.title : ''
  const content = typeof payload.content === 'string' ? payload.content : ''
  const tagsText =
    typeof payload.tags === 'string'
      ? payload.tags
      : asStringList(payload.tags).join(', ')
  const mode = asString(payload.mode) === 'append' ? 'append' : 'replace'
  const patch = (next: Record<string, unknown>) => onChange({ ...payload, ...next })
  const invalid = !title.trim() && !content.trim() && !tagsText.trim()

  const handleConfirm = () => {
    const cleaned: Record<string, unknown> = { ...payload }
    if (title.trim()) cleaned.title = title.trim()
    else delete cleaned.title
    if (content.trim()) cleaned.content = content.trim()
    else delete cleaned.content
    const parsedTags = asStringList(tagsText)
    if (parsedTags.length > 0) cleaned.tags = parsedTags
    else if (payload.tags !== undefined) cleaned.tags = []
    onConfirm(cleaned)
  }

  return (
    <Dialog
      open
      onOpenChange={open => !open && !busy && onCancel()}
      width={40}
      title={en ? 'Edit note update' : '编辑笔记修订草案'}
      description={
        mode === 'append'
          ? (en
            ? 'Refine the title or appended section before saving to your note.'
            : '可微调标题与追加内容，确认后才会更新到原笔记末尾。')
          : (en
            ? 'Refine the note title and content before replacing.'
            : '可微调笔记标题与正文，只有确认后才会更新原笔记。')
      }
      footerStart={
        <span className={s.writeGuard}>
          <ShieldCheck aria-hidden />
          {en ? 'Saved only after your confirmation.' : '只有用户确认后才允许写入。'}
        </span>
      }
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {en ? 'Cancel' : '取消'}
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={invalid}
            onClick={handleConfirm}
          >
            {en ? 'Save edited draft' : '确认写入修改稿'}
          </Button>
        </>
      }
    >
      <div className={s.dialogFields}>
        <Field label={en ? 'Note title' : '笔记标题'} optional htmlFor="un-title">
          <Input
            id="un-title"
            value={title}
            placeholder={en ? 'Leave empty to keep original title' : '留空则保持原标题'}
            onChange={e => patch({ title: e.target.value })}
          />
        </Field>
        <Field
          label={mode === 'append' ? (en ? 'Appended content' : '追加内容') : (en ? 'Note content' : '笔记正文')}
          htmlFor="un-content"
          error={invalid ? (en ? 'Enter at least one update' : '请至少保留一项修订内容') : undefined}
        >
          <Textarea
            id="un-content"
            autoGrow
            maxHeight={240}
            value={content}
            onChange={e => patch({ content: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Tags' : '标签'} optional htmlFor="un-tags">
          <Input
            id="un-tags"
            size="sm"
            value={tagsText}
            placeholder={en ? 'Comma-separated tags' : '用逗号分隔标签'}
            onChange={e => patch({ tags: e.target.value })}
          />
        </Field>
      </div>
    </Dialog>
  )
}

function UpdateReviewCardDraftDialog({
  payload,
  busy,
  en,
  onChange,
  onConfirm,
  onCancel,
}: {
  payload: Record<string, unknown>
  busy: boolean
  en: boolean
  onChange: (next: Record<string, unknown>) => void
  onConfirm: (cleaned: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const front = typeof payload.front === 'string' ? payload.front : ''
  const back = typeof payload.back === 'string' ? payload.back : ''
  const hint = typeof payload.hint === 'string' ? payload.hint : ''
  const deck = typeof payload.deck === 'string' ? payload.deck : ''
  const patch = (next: Record<string, unknown>) => onChange({ ...payload, ...next })
  const invalid = !front.trim() && !back.trim() && !hint.trim() && !deck.trim()

  const handleConfirm = () => {
    const cleaned: Record<string, unknown> = { ...payload }
    if (front.trim()) cleaned.front = front.trim()
    else delete cleaned.front
    if (back.trim()) cleaned.back = back.trim()
    else delete cleaned.back
    if (hint.trim()) cleaned.hint = hint.trim()
    else delete cleaned.hint
    if (deck.trim()) cleaned.deck = deck.trim()
    else delete cleaned.deck
    onConfirm(cleaned)
  }

  return (
    <Dialog
      open
      onOpenChange={open => !open && !busy && onCancel()}
      width={40}
      title={en ? 'Edit review card update' : '编辑复习卡修订草案'}
      description={
        en
          ? 'Refine card wording only — your review schedule and history stay untouched.'
          : '仅修订卡片正面、背面或提示内容，原有复习进度与记录保持不变。'
      }
      footerStart={
        <span className={s.writeGuard}>
          <ShieldCheck aria-hidden />
          {en ? 'Review schedule & history stay intact.' : '仅修订卡片内容，保留原有复习进度与记录'}
        </span>
      }
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {en ? 'Cancel' : '取消'}
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={invalid}
            onClick={handleConfirm}
          >
            {en ? 'Save edited draft' : '确认写入修改稿'}
          </Button>
        </>
      }
    >
      <div className={s.dialogFields}>
        <Field
          label={en ? 'Front' : '卡片正面'}
          htmlFor="urc-front"
          error={invalid ? (en ? 'Enter at least one field' : '请至少保留一项修订内容') : undefined}
        >
          <Textarea
            id="urc-front"
            autoGrow
            maxHeight={160}
            value={front}
            onChange={e => patch({ front: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Back' : '卡片背面'} htmlFor="urc-back">
          <Textarea
            id="urc-back"
            autoGrow
            maxHeight={180}
            value={back}
            onChange={e => patch({ back: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Hint' : '记忆提示'} optional htmlFor="urc-hint">
          <Input
            id="urc-hint"
            value={hint}
            onChange={e => patch({ hint: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Deck' : '所属牌组'} optional htmlFor="urc-deck">
          <Input
            id="urc-deck"
            value={deck}
            onChange={e => patch({ deck: e.target.value })}
          />
        </Field>
      </div>
    </Dialog>
  )
}

function ImportMaterialDraftDialog({
  payload,
  busy,
  en,
  onChange,
  onConfirm,
  onCancel,
}: {
  payload: Record<string, unknown>
  busy: boolean
  en: boolean
  onChange: (next: Record<string, unknown>) => void
  onConfirm: (cleaned: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const title = typeof payload.title === 'string' ? payload.title : ''
  const folderPath = typeof payload.folder_path === 'string' ? payload.folder_path : ''
  const url = asString(payload.url) || asString(payload.source_url)
  const patch = (next: Record<string, unknown>) => onChange({ ...payload, ...next })
  const invalid = !title.trim()

  return (
    <Dialog
      open
      onOpenChange={open => !open && !busy && onCancel()}
      width={38}
      title={en ? 'Edit material import' : '编辑资料入库草案'}
      description={
        en
          ? 'Adjust the material title and target folder before saving to your library.'
          : '可调整资料标题与目标文件夹，只有确认后才会收入资料库。'
      }
      footerStart={
        <span className={s.writeGuard}>
          <ShieldCheck aria-hidden />
          {en ? 'Saved only after your confirmation.' : '只有用户确认后才允许写入。'}
        </span>
      }
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {en ? 'Cancel' : '取消'}
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={invalid}
            onClick={() =>
              onConfirm({
                ...payload,
                title: title.trim(),
                folder_path: folderPath.trim() || null,
              })
            }
          >
            {en ? 'Save edited draft' : '确认写入修改稿'}
          </Button>
        </>
      }
    >
      <div className={s.dialogFields}>
        <Field
          label={en ? 'Material title' : '资料标题'}
          htmlFor="im-title"
          error={invalid ? (en ? 'Title cannot be empty' : '资料标题不能为空') : undefined}
        >
          <Input
            id="im-title"
            value={title}
            placeholder={en ? 'e.g. Raft consensus walkthrough' : '例如：Raft 共识算法精讲'}
            onChange={e => patch({ title: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Folder path' : '目标文件夹'} optional htmlFor="im-folder">
          <Input
            id="im-folder"
            value={folderPath}
            placeholder={en ? 'e.g. Distributed Systems/Consensus' : '例如：分布式系统/共识算法'}
            onChange={e => patch({ folder_path: e.target.value })}
          />
        </Field>
        {url && (
          <div className={s.previewUrl}>
            <Globe size={12} aria-hidden />
            <span className={s.previewUrlText}>{url}</span>
          </div>
        )}
      </div>
    </Dialog>
  )
}

function ReviewCardsDraftDialog({
  payload,
  busy,
  en,
  onChange,
  onConfirm,
  onCancel,
}: {
  payload: Record<string, unknown>
  busy: boolean
  en: boolean
  onChange: (next: Record<string, unknown>) => void
  onConfirm: (cleaned: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const cards = asReviewCards(payload.cards)
  const list = cards.length > 0 ? cards : [{ front: '', back: '', tags: '' }]
  const updateCard = (index: number, patch: Partial<DraftReviewCardItem>) => {
    const next = list.map((card, i) => (i === index ? { ...card, ...patch } : card))
    onChange({ ...payload, cards: next })
  }
  const removeCard = (index: number) => {
    onChange({ ...payload, cards: list.filter((_, i) => i !== index) })
  }
  const addCard = () => {
    if (list.length >= 12) return
    onChange({ ...payload, cards: [...list, { front: '', back: '', tags: '' }] })
  }

  const validCards = list
    .map(card => ({ front: card.front.trim(), back: card.back.trim(), tags: card.tags.trim() }))
    .filter(card => card.front && card.back)
  const invalid = validCards.length === 0 || list.some(card => !card.front.trim() || !card.back.trim())

  return (
    <Dialog
      open
      onOpenChange={open => !open && !busy && onCancel()}
      width={42}
      title={en ? 'Edit review cards' : '编辑复习卡草案'}
      description={en ? 'Review each card front and back. Nothing is saved until you confirm.' : '请核对每张复习卡的正反面内容，只有确认后才会写入。'}
      footerStart={
        <span className={s.writeGuard}>
          <ShieldCheck aria-hidden />
          {en ? 'Saved only after your confirmation.' : '只有用户确认后才允许写入。'}
        </span>
      }
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {en ? 'Cancel' : '取消'}
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={invalid}
            onClick={() => onConfirm({ ...payload, cards: validCards })}
          >
            {en ? 'Save edited draft' : '确认写入修改稿'}
          </Button>
        </>
      }
    >
      <div className={s.dialogFields}>
        <div className={s.editorCardList}>
          {list.map((card, idx) => (
            <div key={idx} className={s.editorCardItem}>
              <div className={s.editorCardHead}>
                <span className={s.editorCardIndex}>
                  {en ? `Card ${idx + 1}` : `卡片 ${idx + 1}`}
                </span>
                {list.length > 1 && (
                  <IconButton
                    label={en ? `Remove card ${idx + 1}` : `删除第 ${idx + 1} 张卡片`}
                    size="sm"
                    noTooltip
                    disabled={busy}
                    onClick={() => removeCard(idx)}
                  >
                    <Trash2 />
                  </IconButton>
                )}
              </div>
              <Field
                label={en ? 'Front (question / prompt)' : '正面（问题 / 提示）'}
                htmlFor={`rc-front-${idx}`}
                error={!card.front.trim() ? (en ? 'Front cannot be empty' : '正面内容不能为空') : undefined}
              >
                <Textarea
                  id={`rc-front-${idx}`}
                  autoGrow
                  maxHeight={160}
                  value={card.front}
                  onChange={e => updateCard(idx, { front: e.target.value })}
                />
              </Field>
              <Field
                label={en ? 'Back (answer / key point)' : '背面（答案 / 要点）'}
                htmlFor={`rc-back-${idx}`}
                error={!card.back.trim() ? (en ? 'Back cannot be empty' : '背面内容不能为空') : undefined}
              >
                <Textarea
                  id={`rc-back-${idx}`}
                  autoGrow
                  maxHeight={180}
                  value={card.back}
                  onChange={e => updateCard(idx, { back: e.target.value })}
                />
              </Field>
              <Field label={en ? 'Tags' : '标签'} optional htmlFor={`rc-tags-${idx}`}>
                <Input
                  id={`rc-tags-${idx}`}
                  size="sm"
                  value={card.tags}
                  placeholder={en ? 'Comma-separated tags' : '用逗号分隔标签'}
                  onChange={e => updateCard(idx, { tags: e.target.value })}
                />
              </Field>
            </div>
          ))}
        </div>
        {list.length < 12 && (
          <Button
            variant="ghost"
            size="sm"
            icon={<Plus />}
            disabled={busy}
            onClick={addCard}
            style={{ alignSelf: 'flex-start' }}
          >
            {en ? 'Add card' : '添加一张卡片'}
          </Button>
        )}
      </div>
    </Dialog>
  )
}

function WrongQuestionDraftDialog({
  payload,
  busy,
  en,
  onChange,
  onConfirm,
  onCancel,
}: {
  payload: Record<string, unknown>
  busy: boolean
  en: boolean
  onChange: (next: Record<string, unknown>) => void
  onConfirm: (cleaned: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const content = typeof payload.content === 'string' ? payload.content : ''
  const knowledgePoint = typeof payload.knowledge_point === 'string' ? payload.knowledge_point : ''
  const answer = typeof payload.answer === 'string' ? payload.answer : ''
  const explanation = typeof payload.explanation === 'string' ? payload.explanation : ''
  const patch = (next: Record<string, unknown>) => onChange({ ...payload, ...next })
  const invalid = !content.trim()

  return (
    <Dialog
      open
      onOpenChange={open => !open && !busy && onCancel()}
      width={40}
      title={en ? 'Edit mistake draft' : '编辑错题草案'}
      description={en ? 'Review the question, answer, and explanation. Nothing is saved until you confirm.' : '请核对题目、答案与解析，只有确认后才会收入错题本。'}
      footerStart={
        <span className={s.writeGuard}>
          <ShieldCheck aria-hidden />
          {en ? 'Saved only after your confirmation.' : '只有用户确认后才允许写入。'}
        </span>
      }
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {en ? 'Cancel' : '取消'}
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={invalid}
            onClick={() =>
              onConfirm({
                ...payload,
                content: content.trim(),
                knowledge_point: knowledgePoint.trim(),
                answer: answer.trim(),
                explanation: explanation.trim(),
              })
            }
          >
            {en ? 'Save edited draft' : '确认写入修改稿'}
          </Button>
        </>
      }
    >
      <div className={s.dialogFields}>
        <Field
          label={en ? 'Question' : '题目内容'}
          htmlFor="wq-content"
          error={invalid ? (en ? 'Question content is required' : '题目内容不能为空') : undefined}
        >
          <Textarea
            id="wq-content"
            reading
            autoGrow
            maxHeight={220}
            value={content}
            onChange={e => patch({ content: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Knowledge point' : '知识点'} optional htmlFor="wq-kp">
          <Input
            id="wq-kp"
            value={knowledgePoint}
            placeholder={en ? 'e.g. B+ tree secondary index' : '例如：InnoDB 二级索引'}
            onChange={e => patch({ knowledge_point: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Reference answer' : '参考答案'} optional htmlFor="wq-answer">
          <Textarea
            id="wq-answer"
            autoGrow
            maxHeight={180}
            value={answer}
            onChange={e => patch({ answer: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Explanation / mistake analysis' : '解析与错因'} optional htmlFor="wq-explanation">
          <Textarea
            id="wq-explanation"
            reading
            autoGrow
            maxHeight={220}
            value={explanation}
            onChange={e => patch({ explanation: e.target.value })}
          />
        </Field>
      </div>
    </Dialog>
  )
}

export function ActionDraftCards({ drafts }: { drafts: ChatActionDraft[] }) {
  const en = useLocaleStore(st => st.locale) === 'en-US'
  const ctxQc = useContext(QueryClientContext)
  const qc = ctxQc ?? queryClient
  const title = en ? titleEn : titleZh
  const [changed, setChanged] = useState<Record<number, ChatActionDraft>>({})
  const [busyIds, setBusyIds] = useState<Set<number>>(() => new Set())
  const inFlightRef = useRef<Set<number>>(new Set())
  const stackRef = useRef<HTMLDivElement | null>(null)
  const [editing, setEditing] = useState<ChatActionDraft | null>(null)
  const [editorPayload, setEditorPayload] = useState<Record<string, unknown>>({})

  const resolved = drafts.map(d => changed[d.id] || d)
  if (!resolved.length) return null

  const setDraftBusy = (id: number, active: boolean) => {
    if (active) inFlightRef.current.add(id)
    else inFlightRef.current.delete(id)
    setBusyIds(prev => {
      const next = new Set(prev)
      if (active) next.add(id)
      else next.delete(id)
      return next
    })
  }

  const act = async (
    draft: ChatActionDraft,
    action: 'confirm' | 'dismiss',
    payload?: Record<string, unknown>,
  ) => {
    const updated = await decide(draft, action, payload)
    setChanged(previous => ({ ...previous, [draft.id]: updated }))
    return updated
  }

  const perform = async (
    draft: ChatActionDraft,
    action: 'confirm' | 'dismiss',
    payload?: Record<string, unknown>,
  ) => {
    if (inFlightRef.current.has(draft.id)) return
    setDraftBusy(draft.id, true)
    try {
      await act(draft, action, payload)
      if (action === 'confirm') {
        invalidateForIntent(qc, draft.intent)
        void syncEngine.syncAll()
        window.dispatchEvent(new CustomEvent('mx:draft-committed', { detail: { intent: draft.intent, count: 1 } }))
        toast.success(en ? 'Saved after confirmation' : '已按确认内容写入')
      }
      setEditing(prev => (prev?.id === draft.id ? null : prev))
      requestAnimationFrame(() => {
        const root = stackRef.current
        if (!root) return
        const nextBtn = root.querySelector<HTMLButtonElement>('[data-status="pending"] button:not(:disabled)')
        if (nextBtn) {
          nextBtn.focus({ preventScroll: true })
          return
        }
        const settledHead = root.querySelector<HTMLElement>(`[data-draft-id="${draft.id}"] header`)
        settledHead?.focus({ preventScroll: true })
      })
    } catch (e) {
      toast.error(e instanceof Error ? e.message : (en ? 'Could not update draft' : '草案操作失败'))
    } finally {
      setDraftBusy(draft.id, false)
    }
  }

  const openEdit = (draft: ChatActionDraft) => {
    if (inFlightRef.current.has(draft.id)) return
    setEditing(draft)
    setEditorPayload(draft.payload ?? {})
  }

  // Plans require a dated full-preview confirmation. They must NEVER
  // be included in the generic multi-draft one-click approval.
  const pending = resolved.filter(d => d.status === 'pending' && d.intent !== 'propose_study_plan')
  const anyPendingBusy = pending.some(d => busyIds.has(d.id))

  const confirmAll = async () => {
    const targets = pending.filter(item => !inFlightRef.current.has(item.id))
    if (!targets.length) return
    for (const item of targets) setDraftBusy(item.id, true)
    const confirmedIntents = new Set<ChatActionDraft['intent']>()
    let failed = 0
    try {
      for (const item of targets) {
        try {
          await act(item, 'confirm')
          confirmedIntents.add(item.intent)
        } catch {
          failed += 1
        } finally {
          setDraftBusy(item.id, false)
        }
      }
      if (confirmedIntents.size > 0) {
        for (const intent of confirmedIntents) invalidateForIntent(qc, intent)
        void syncEngine.syncAll()
        const primaryIntent = Array.from(confirmedIntents)[0]
        window.dispatchEvent(new CustomEvent('mx:draft-committed', { detail: { intent: primaryIntent, count: confirmedIntents.size } }))
      }
      if (failed === 0) {
        toast.success(en ? 'All pending drafts confirmed' : '已确认所有待写入草案')
      } else {
        toast.error(en ? 'Some drafts failed; review each one' : '部分草案写入失败，请逐条核对')
      }
    } finally {
      for (const item of targets) {
        if (inFlightRef.current.has(item.id)) setDraftBusy(item.id, false)
      }
    }
  }

  const editingBusy = editing ? busyIds.has(editing.id) : false

  return (
    <div ref={stackRef} className={s.stack} aria-label={en ? 'Write drafts' : '写入草案'}>
      {resolved.map(draft => draft.intent === 'propose_study_plan' ? (
        <PlanProposalCard key={draft.id} draft={draft} />
      ) : (
        <article key={draft.id} data-draft-id={draft.id} className={s.card} data-status={draft.status}>
          <header className={s.head} tabIndex={-1}>
            <span className={s.icon}>{draftIcon(draft.intent)}</span>
            <strong className={s.title}>{title[draft.intent] || draft.intent}</strong>
            {draft.tool_call_id.startsWith('auto_wrong:') && (
              <span className={s.sourceTag}>
                {en ? 'Found after the chat' : '对话后自动发现'}
              </span>
            )}
            <span className={s.headRight}>
              {draft.status !== 'pending' && (
                <span className={s.statusStamp} data-tone={draft.status}>
                  {draft.status === 'confirmed' && <Check aria-hidden />}
                  {draft.status === 'confirmed'
                    ? (en ? 'Saved' : '已写入')
                    : draft.status === 'dismissed'
                      ? (en ? 'Dismissed' : '已放弃')
                      : (en ? 'Expired' : '已过期')}
                </span>
              )}
            </span>
          </header>

          <DraftPreview draft={draft} en={en} />
          <DraftConfirmedResult draft={draft} en={en} />

          <div className={s.actionsCollapse} data-open={draft.status === 'pending' || undefined}>
            <div
              className={s.actionsInner}
              aria-hidden={draft.status !== 'pending' || undefined}
              ref={el => {
                if (el) (el as HTMLElement & { inert?: boolean }).inert = draft.status !== 'pending'
              }}
            >
              <div className={s.actions}>
                <SplitAction
                  tone="ink"
                  size="sm"
                  icon={<Check />}
                  label={confirmButtonLabel(draft.intent, en)}
                  loading={busyIds.has(draft.id)}
                  onClick={() => void perform(draft, 'confirm')}
                  secondary={
                    EDITABLE_INTENTS.has(draft.intent)
                      ? {
                          icon: <Pencil />,
                          ariaLabel: en ? 'Edit before saving' : '编辑后写入',
                          title: en ? 'Edit before saving' : '编辑后写入',
                          onClick: () => openEdit(draft),
                        }
                      : undefined
                  }
                />
                <Button
                  size="sm"
                  variant="editorial"
                  className={s.dismissBtn}
                  loading={busyIds.has(draft.id)}
                  onClick={() => void perform(draft, 'dismiss')}
                >
                  {en ? 'Dismiss' : '略过'}
                </Button>
              </div>
            </div>
          </div>
        </article>
      ))}
      {resolved.length > 1 && pending.length > 1 && (
        <div className={s.batchDock}>
          <GlassCapsule
            className={s.batchBar}
            magnetic={false}
            role="region"
            aria-label={en ? 'Batch confirm drafts' : '批量确认草案'}
          >
            <span className={s.batchHint}>
              {en ? `${pending.length} drafts awaiting confirmation` : `共 ${pending.length} 项待确认草案`}
            </span>
            <Button
              size="sm"
              variant="primary"
              className={s.batchConfirmBtn}
              icon={<Check />}
              loading={anyPendingBusy}
              onClick={() => void confirmAll()}
            >
              {en ? `Confirm all (${pending.length})` : `全部确认（${pending.length} 项）`}
            </Button>
          </GlassCapsule>
        </div>
      )}
      {editing && EXISTING_EDITOR.has(editing.intent) && (
        <WriteDraftDialog
          draft={{
            intent: editing.intent as AgentWriteIntent,
            draft: editorPayload,
            summary: title[editing.intent],
            requires_confirmation: true,
          } as AgentWriteDraftResponse}
          busy={editingBusy}
          onChange={next => setEditorPayload(next.draft)}
          onCancel={() => setEditing(null)}
          onConfirm={() => void perform(editing, 'confirm', editorPayload)}
        />
      )}
      {editing && editing.intent === 'create_review_cards' && (
        <ReviewCardsDraftDialog
          payload={editorPayload}
          busy={editingBusy}
          en={en}
          onChange={setEditorPayload}
          onCancel={() => setEditing(null)}
          onConfirm={cleaned => void perform(editing, 'confirm', cleaned)}
        />
      )}
      {editing && editing.intent === 'add_wrong_question' && (
        <WrongQuestionDraftDialog
          payload={editorPayload}
          busy={editingBusy}
          en={en}
          onChange={setEditorPayload}
          onCancel={() => setEditing(null)}
          onConfirm={cleaned => void perform(editing, 'confirm', cleaned)}
        />
      )}
      {editing && editing.intent === 'import_material' && (
        <ImportMaterialDraftDialog
          payload={editorPayload}
          busy={editingBusy}
          en={en}
          onChange={setEditorPayload}
          onCancel={() => setEditing(null)}
          onConfirm={cleaned => void perform(editing, 'confirm', cleaned)}
        />
      )}
      {editing && editing.intent === 'update_note' && (
        <UpdateNoteDraftDialog
          payload={editorPayload}
          busy={editingBusy}
          en={en}
          onChange={setEditorPayload}
          onCancel={() => setEditing(null)}
          onConfirm={cleaned => void perform(editing, 'confirm', cleaned)}
        />
      )}
      {editing && editing.intent === 'update_review_card' && (
        <UpdateReviewCardDraftDialog
          payload={editorPayload}
          busy={editingBusy}
          en={en}
          onChange={setEditorPayload}
          onCancel={() => setEditing(null)}
          onConfirm={cleaned => void perform(editing, 'confirm', cleaned)}
        />
      )}
    </div>
  )
}
