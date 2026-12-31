import { ApiRequestError, apiDownloadTextFile, apiFetch } from './apiClient'
import type { RetrievalProjectionStatus } from './aiSettingsApi'

export interface KnowledgeExtractionStatus {
  status: 'not_started' | 'queued' | 'running' | 'succeeded' | 'partial' | 'failed' | 'cancelled'
  pending_claim_count: number
  pending_resolution_count: number
  deterministic_status: string
  llm_status: string
}

export interface MaterialExtractionReportFont {
  base_font?: string | null
  subtype?: string | null
  ordering?: string | null
  has_to_unicode?: boolean | null
  font_bytes?: number | null
}

export interface MaterialExtractionReport {
  verdict?: string | null
  text?: {
    chars?: number
    han_chars?: number
    rare_chars?: number
    rare_hits?: number
    rare_ratio?: number
    map_hits?: number
    lexicon?: string | null
    samples?: Array<{ char: string; count: number; context: string }> | null
  } | null
  pages?: {
    pages?: number
    sampled?: boolean
    median_han_per_page?: number
    sparse_pages?: number
    image_only_pages?: number
    image_only_ratio?: number
  } | null
  fonts?: {
    fonts?: MaterialExtractionReportFont[] | null
    stripped_fonts?: number
    font_count?: number
    identity_ordering?: number
  } | null
  repair?: { applied?: boolean; rules?: number; total?: number } | null
  actions?: string[] | null
}

export interface MaterialExtractionReportResponse {
  available: boolean
  report: MaterialExtractionReport | null
  title: string
  page_count?: number | null
  content_status?: string | null
}

export interface MaterialItem {
  id: number
  title: string
  file_path?: string | null
  file_type?: string | null
  content?: string | null
  content_status?: string | null
  content_revision?: string | null
  outline_status?: string | null
  page_count?: number | null
  book_mindmap_source?: string | null
  doc_role?: 'textbook' | 'notes' | 'exam' | 'reference' | string
  doc_role_source?: 'auto' | 'manual' | string
  created_at: string
  updated_at: string
  project_ids?: number[] | null
  retrieval_projection?: RetrievalProjectionStatus | null
  knowledge_extraction?: KnowledgeExtractionStatus | null
  extraction_report?: MaterialExtractionReport | null
}

export interface MaterialUploadResult extends MaterialItem {
  duplicate: boolean
}

export interface MaterialArchiveSkippedItem {
  filename: string
  reason: string
}

export interface MaterialArchiveUploadResult {
  uploaded: MaterialUploadResult[]
  skipped: MaterialArchiveSkippedItem[]
  failed: MaterialArchiveSkippedItem[]
  total_entries: number
}

export interface MaterialSearchResult {
  material_id: number
  title: string
  score: number
  text: string
}

export interface MaterialChapter {
  id: number
  title: string
  parent_id?: number | null
  order_index?: number | null
  page_start?: number | null
  page_end?: number | null
  content_status?: string | null
  has_content?: boolean
  has_mindmap?: boolean
  mindmap_source?: string | null
  distilled_mindmap_source?: string | null
  mindmap_origin?: 'custom' | 'distillation' | 'outline' | string | null
  mindmap_updated_at?: string | null
  mastery_level?: number | null
  mastery_projection?: import('./learningApi').ChapterMasteryProjection
  ai_summary?: { source: 'ai_unverified'; key_points: string[]; question_types: string[] } | null
}

export async function listMaterials(limit = 100, skip = 0): Promise<MaterialItem[]> {
  const requested = Math.max(0, limit)
  if (requested === 0) return []

  const items: MaterialItem[] = []
  let offset = Math.max(0, skip)
  while (items.length < requested) {
    const pageSize = Math.min(100, requested - items.length)
    const page = await apiFetch<MaterialItem[]>(`/api/materials/?skip=${offset}&limit=${pageSize}`)
    items.push(...page)
    if (page.length < pageSize) break
    offset += page.length
  }
  return items
}

export async function searchMaterials(
  query: string,
  options: { projectId?: number; topK?: number } = {},
): Promise<MaterialSearchResult[]> {
  const params = new URLSearchParams({ query })
  if (options.projectId != null) params.set('project_id', String(options.projectId))
  if (options.topK != null) params.set('top_k', String(options.topK))
  return apiFetch<MaterialSearchResult[]>(`/api/materials/search?${params.toString()}`)
}

export async function uploadMaterial(
  file: File,
  options: { title?: string; syncToRag?: boolean; signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<MaterialUploadResult> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('title', options.title || file.name)
  formData.append('sync_to_rag', options.syncToRag === false ? 'false' : 'true')
  return apiFetch<MaterialUploadResult>('/api/materials/upload', {
    method: 'POST',
    body: formData,
    signal: options.signal,
    timeoutMs: options.timeoutMs ?? 120_000,
    quiet: true,
  })
}

export async function uploadMaterialArchive(
  file: File,
  options: { syncToRag?: boolean; baseFolder?: string; signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<MaterialArchiveUploadResult> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('sync_to_rag', options.syncToRag === false ? 'false' : 'true')
  if (options.baseFolder && options.baseFolder.trim()) {
    formData.append('base_folder', options.baseFolder.trim())
  }
  return apiFetch<MaterialArchiveUploadResult>('/api/materials/upload-archive', {
    method: 'POST',
    body: formData,
    signal: options.signal,
    timeoutMs: options.timeoutMs ?? 300_000,
    quiet: true,
  })
}

export async function importMaterialFromUrl(
  url: string,
  options: { title?: string; syncToRag?: boolean } = {},
): Promise<MaterialUploadResult> {
  return apiFetch<MaterialUploadResult>('/api/materials/import-url', {
    method: 'POST',
    body: JSON.stringify({
      url: url.trim(),
      title: options.title?.trim() || undefined,
      sync_to_rag: options.syncToRag !== false,
    }),
  })
}

export function materialFileUrl(materialId: number): string {
  return `/api/materials/${materialId}/file`
}

export function materialPreviewPdfUrl(materialId: number): string {
  return `/api/materials/${materialId}/preview-pdf`
}

export function materialAssetUrl(materialId: number, rawSrc: string): string {
  const trimmed = (rawSrc || '').trim()
  if (!trimmed) return ''
  if (/^(https?:|data:|blob:|\/api\/)/i.test(trimmed)) return trimmed
  const withoutQuery = trimmed.split(/[?#]/)[0]
  const rawSegments = withoutQuery.replace(/\\/g, '/').split('/')
  const normalized: string[] = []
  for (const seg of rawSegments) {
    if (!seg || seg === '.') continue
    if (seg === '..') {
      if (normalized.length > 0) normalized.pop()
      continue
    }
    normalized.push(seg)
  }
  const clean = normalized
    .map(seg => {
      try {
        return encodeURIComponent(decodeURIComponent(seg))
      } catch {
        return encodeURIComponent(seg)
      }
    })
    .join('/')
  if (!clean) return trimmed
  return `/api/materials/${materialId}/assets/${clean}`
}

export interface MaterialImageItem {
  material_id: number
  material_title: string
  asset_path: string
  url: string
  alt: string
  filename: string
  width?: number | null
  height?: number | null
  media_type?: string | null
  source: string
  context_snippet?: string
}

export async function listMaterialImages(
  materialId: number,
): Promise<{ material_id: number; images: MaterialImageItem[] }> {
  return apiFetch<{ material_id: number; images: MaterialImageItem[] }>(
    `/api/materials/${materialId}/images`,
  )
}

export function materialImageCropUrl(
  materialId: number,
  assetPath: string,
  bbox: [number, number, number, number],
): string {
  const [x, y, w, h] = bbox
  const params = new URLSearchParams({
    asset: assetPath || '__file__',
    x: String(x),
    y: String(y),
    w: String(w),
    h: String(h),
  })
  return `/api/materials/${materialId}/image-crop?${params.toString()}`
}

export async function uploadMaterialAsset(
  materialId: number,
  file: File,
  relativePath: string,
  options: { signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<{ ok: boolean; path: string }> {
  const formData = new FormData()
  formData.append('relative_path', relativePath)
  formData.append('file', file)
  return apiFetch<{ ok: boolean; path: string }>(`/api/materials/${materialId}/assets`, {
    method: 'POST',
    body: formData,
    signal: options.signal,
    timeoutMs: options.timeoutMs ?? 60_000,
    quiet: true,
  })
}

export async function getMaterial(materialId: number): Promise<MaterialItem> {
  return apiFetch<MaterialItem>(`/api/materials/${materialId}`)
}

export async function getMaterialExtractionReport(
  materialId: number,
): Promise<MaterialExtractionReportResponse> {
  return apiFetch<MaterialExtractionReportResponse>(
    `/api/materials/${materialId}/extraction-report`,
  )
}

export async function createMaterial(data: {
  title: string
  content?: string
  file_type?: string
}): Promise<MaterialItem> {
  return apiFetch<MaterialItem>('/api/materials/create', {
    method: 'POST',
    body: JSON.stringify({
      title: data.title,
      content: data.content,
      file_type: data.file_type ?? 'md',
    }),
  })
}

export async function updateMaterial(
  materialId: number,
  data: { title?: string; content?: string },
): Promise<MaterialItem> {
  return apiFetch<MaterialItem>(`/api/materials/${materialId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function deleteMaterial(materialId: number): Promise<void> {
  await apiFetch(`/api/materials/${materialId}`, { method: 'DELETE' })
}

export async function listMaterialChapters(materialId: number): Promise<MaterialChapter[]> {
  return apiFetch<MaterialChapter[]>(`/api/materials/${materialId}/chapters`)
}

export interface DynamicRoadmapStep {
  order: number
  chapter_id: number
  title: string
  stage: string
  priority: 'core' | 'recommended' | 'optional'
  skippable: boolean
  skip_reason?: string | null
  reason: string
  prerequisites: number[]
  estimated_minutes: number
}

export interface DynamicMaterialRoadmap {
  generated_by: 'ai' | 'rules'
  reordered: boolean
  summary: string
  user_intent?: string | null
  updated_at?: string | null
  steps: DynamicRoadmapStep[]
}

export interface MaterialWorkspace {
  material_id: number
  title: string
  file_type?: string | null
  doc_role?: 'textbook' | 'notes' | 'exam' | 'reference' | string
  is_ground_truth_material?: boolean
  ground_truth_warning?: string | null
  page_count?: number | null
  outline_status: string
  is_scanned: boolean
  goal_id?: number | null
  book_mindmap_source: string
  merged_mindmap_source: string
  chapters_with_mindmap: number
  chapters_from_distillation?: number
  mindmap_origin?: 'custom' | 'distillation' | 'hybrid' | 'outline' | string | null
  dynamic_roadmap: DynamicMaterialRoadmap
  roadmap_status?: 'generated' | 'retained' | 'rules' | 'empty' | 'cached'
  chapters: MaterialChapter[]
}

export interface ChapterExtractResult {
  chapter_id: number
  material_id: number
  title: string
  page_start?: number | null
  page_end?: number | null
  content_status: string
  content: string
  extracted_now: boolean
  is_scanned: boolean
  subchapters_created: number
  subchapters: Array<{
    id: number
    title: string
    page_start?: number | null
    page_end?: number | null
    content_status?: string | null
  }>
}

export interface ChapterMindmapSaveResult {
  material_id: number
  chapter_id: number
  title: string
  mindmap_source: string
  mindmap_updated_at?: string | null
  merged_mindmap_source: string
  chapters_with_mindmap: number
  total_chapters: number
}

export interface MergedMindmapResult {
  material_id: number
  title: string
  merged_mindmap_source: string
  chapters_with_mindmap: number
  total_chapters: number
}

export interface ExportMindmapNoteResult {
  note_id: number
  title: string
  material_id: number
  chapter_id?: number | null
  scope: 'chapter' | 'merged'
}

export async function getMaterialWorkspace(materialId: number): Promise<MaterialWorkspace> {
  return apiFetch<MaterialWorkspace>(`/api/materials/${materialId}/workspace`)
}

export async function prepareMaterialWorkspace(
  materialId: number,
  options: { user_intent?: string; force_refresh?: boolean } = {},
): Promise<MaterialWorkspace> {
  return apiFetch<MaterialWorkspace>(`/api/materials/${materialId}/workspace/prepare`, {
    method: 'POST',
    body: JSON.stringify(options),
  })
}

export async function extractMaterialChapter(
  materialId: number,
  chapterId: number,
): Promise<ChapterExtractResult> {
  return apiFetch<ChapterExtractResult>(`/api/materials/${materialId}/chapters/${chapterId}/extract`, {
    method: 'POST',
  })
}

export async function saveChapterMindmap(
  materialId: number,
  chapterId: number,
  mindmapSource: string,
): Promise<ChapterMindmapSaveResult> {
  return apiFetch<ChapterMindmapSaveResult>(`/api/materials/${materialId}/chapters/${chapterId}/mindmap`, {
    method: 'PUT',
    body: JSON.stringify({ mindmap_source: mindmapSource }),
  })
}

export async function getMergedMaterialMindmap(materialId: number): Promise<MergedMindmapResult> {
  return apiFetch<MergedMindmapResult>(`/api/materials/${materialId}/mindmap/merged`)
}

export async function exportMaterialMindmapToNote(
  materialId: number,
  body: { scope: 'chapter' | 'merged'; chapter_id?: number; title?: string },
): Promise<ExportMindmapNoteResult> {
  return apiFetch<ExportMindmapNoteResult>(`/api/materials/${materialId}/mindmap/export-note`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export type MaterialDocRole = 'textbook' | 'notes' | 'exam' | 'reference'

export interface MaterialOcrJob {
  id: string
  scope: 'full' | 'chapter' | 'toc' | 'pages' | string
  chapter_id?: number | null
  start_page: number
  end_page: number
  total_pages: number
  completed_pages: number
  cached_pages: number
  failed_pages: number
  status: 'running' | 'completed' | 'cancelled' | 'failed' | string
  error_message?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface MaterialOcrStatus {
  material_id: number
  is_scanned: boolean
  page_count: number
  recognized_pages: number
  recognized_page_numbers: number[]
  thin_doc_threshold: number
  active_job: MaterialOcrJob | null
  latest_job: MaterialOcrJob | null
}

export async function getMaterialOcrStatus(materialId: number): Promise<MaterialOcrStatus | null> {
  try {
    return await apiFetch<MaterialOcrStatus>(`/api/materials/${materialId}/ocr/status`, {
      quiet: true,
    })
  } catch (err) {
    if (err instanceof ApiRequestError && (err.status === 404 || err.status === 405)) {
      return null
    }
    throw err
  }
}

export async function startMaterialOcr(
  materialId: number,
  body: {
    scope: 'full' | 'chapter' | 'toc' | 'pages'
    chapter_id?: number
    start_page?: number
    end_page?: number
  },
): Promise<{ ok: boolean; job: MaterialOcrJob; status: MaterialOcrStatus }> {
  return apiFetch<{ ok: boolean; job: MaterialOcrJob; status: MaterialOcrStatus }>(
    `/api/materials/${materialId}/ocr/start`,
    {
      method: 'POST',
      body: JSON.stringify(body),
      quiet: true,
    },
  )
}

export async function cancelMaterialOcrJob(
  materialId: number,
  jobId: string,
): Promise<{ ok: boolean; job: MaterialOcrJob }> {
  return apiFetch<{ ok: boolean; job: MaterialOcrJob }>(
    `/api/materials/${materialId}/ocr/jobs/${encodeURIComponent(jobId)}/cancel`,
    {
      method: 'POST',
      quiet: true,
    },
  )
}

export async function updateMaterialDocRole(
  materialId: number,
  docRole: MaterialDocRole,
): Promise<{ ok: boolean; id: number; doc_role: MaterialDocRole; doc_role_source: string }> {
  return apiFetch<{ ok: boolean; id: number; doc_role: MaterialDocRole; doc_role_source: string }>(
    `/api/materials/${materialId}/doc-role`,
    {
      method: 'PATCH',
      body: JSON.stringify({ doc_role: docRole }),
    },
  )
}

export interface FolderMindmapFileItem {
  id: number
  title: string
  display_name: string
  sub_folder: string
  file_type: string
  doc_role: MaterialDocRole | string
  doc_role_source: string
  included: boolean
  has_detailed_mindmap: boolean
  chapter_count: number
  page_count?: number | null
}

export interface FolderMindmapResponse {
  folder_path: string
  folder_name: string
  mindmap_source: string
  is_custom_edited: boolean
  included_count: number
  skipped_exam_count: number
  skipped_other_count: number
  files: FolderMindmapFileItem[]
  updated_at?: string | null
  reorganized_by_ai?: boolean
  source_kind?: 'custom' | 'ai' | 'merged'
  mindmap_origin?: 'custom' | 'ai_reorganized' | 'distillation' | 'hybrid' | 'outline' | string | null
  reorganization_status?: 'generated' | 'custom_preserved' | 'changed' | 'no_content' | 'unavailable' | 'invalid' | 'timeout' | 'failed'
}

export async function getFolderMindmap(folderPath: string): Promise<FolderMindmapResponse> {
  return apiFetch<FolderMindmapResponse>(
    `/api/materials/folders/mindmap?folder=${encodeURIComponent(folderPath)}`,
  )
}

export async function updateFolderMindmap(body: {
  folder_path: string
  included_material_ids?: number[]
  excluded_material_ids?: number[]
  mindmap_source?: string
  reset_to_merged?: boolean
}): Promise<FolderMindmapResponse> {
  return apiFetch<FolderMindmapResponse>('/api/materials/folders/mindmap', {
    method: 'PUT',
    body: JSON.stringify(body),
  })
}

export async function reorganizeFolderMindmap(folderPath: string): Promise<FolderMindmapResponse> {
  return apiFetch<FolderMindmapResponse>('/api/materials/folders/mindmap/reorganize', {
    method: 'POST',
    body: JSON.stringify({ folder_path: folderPath }),
    timeoutMs: 120_000,
  })
}

export async function exportFolderMindmapToNote(
  folderPath: string,
  title?: string,
): Promise<{ ok: boolean; note_id: number; title: string; route: string }> {
  return apiFetch<{ ok: boolean; note_id: number; title: string; route: string }>(
    '/api/materials/folders/mindmap/export-note',
    {
      method: 'POST',
      body: JSON.stringify({
        folder_path: folderPath,
        ...(title ? { title } : {}),
      }),
    },
  )
}

export interface ChapterDistillationProgress {
  chapter_id: number
  title: string
  parent_id: number | null
  status: 'completed' | 'needs_review' | 'running' | 'queued_priority' | 'queued' | 'failed' | 'scanned' | 'skipped_low_value' | 'cancelled' | 'disabled' | 'idle'
  percent: number
  concepts_count: number
  label: string
  priority: number | null
  updated_at: string | null
  can_trigger: boolean
}

export interface BookDistillationProgress {
  status: 'completed' | 'running' | 'queued' | 'partial' | 'failed' | 'scanned_only' | 'skipped_low_value' | 'cancelled' | 'disabled' | 'idle'
  percent: number
  distilled_chapters: number
  total_chapters: number
  scanned_chapters: number
  running_chapters: number
  queued_chapters: number
  failed_chapters: number
  needs_review_chapters: number
  book_synthesis_status: 'ready' | 'running' | 'queued' | 'pending_chapters' | 'not_needed' | 'idle'
  label: string
  detail: string
  can_trigger: boolean
  queue_position?: number | null
  is_upgrading?: boolean
  deferred_reason?: string | null
  next_retry_at?: string | null
}

export interface MaterialDistillationProgress {
  doc_role: string
  is_active: boolean
  book: BookDistillationProgress
  chapters: ChapterDistillationProgress[]
  chapters_by_id: Record<string, ChapterDistillationProgress>
}

export interface MaterialDistillationUpgradeInfo {
  current_version: string
  has_legacy_upgrade: boolean
  legacy_item_count: number
  protected_human_confirmed_count: number
  estimated_total_tokens: number
  is_upgrading?: boolean
  running_count?: number
  queued_count?: number
  queued_or_running_count?: number
  upgrade_percent?: number
}

export interface LegacyMaterialUpgradeItem {
  material_id: number
  title: string
  legacy_item_count: number
  scopes: string[]
  estimated_total_tokens: number
}

export interface DistillationBatchProgress {
  is_active: boolean
  running_count: number
  queued_count: number
  completed_jobs: number
  failed_jobs: number
  total_jobs: number
  percent: number
  current_titles: string[]
}

export interface DistillationUpgradeStatus {
  current_version: string
  has_legacy_upgrades: boolean
  legacy_material_count: number
  legacy_item_count: number
  legacy_folder_count: number
  protected_human_confirmed_count: number
  queued_or_running_count: number
  estimated_input_tokens: number
  estimated_output_tokens: number
  estimated_total_tokens: number
  materials: LegacyMaterialUpgradeItem[]
  is_upgrading?: boolean
  running_count?: number
  queued_count?: number
  upgrade_total_jobs?: number
  upgrade_completed_jobs?: number
  upgrade_failed_jobs?: number
  upgrade_percent?: number
  current_upgrading_titles?: string[]
  recently_completed_count?: number
  recent_failed_count?: number
  last_failure_reason?: string | null
  batch_progress?: DistillationBatchProgress | null
}

export interface DistillationUpgradeTriggerResult {
  status: string
  queued_jobs: number
  already_queued_jobs?: number
  material_count: number
  folder_count: number
  skipped_human_confirmed: number
  estimated_total_tokens: number
}

export type DistillationDifficultyTier = 'foundation' | 'intermediate' | 'advanced' | 'mixed'

export interface DifficultyProfile {
  tier: DistillationDifficultyTier
  concept_depth?: string
  exercise_difficulty?: string
  audience_hint?: string
}

export type FolderCollectionMode = 'sequential_chapters' | 'parallel_multi_source' | 'mixed'

export interface FolderSourceProfile {
  material_id: number
  title: string
  difficulty_tier: DistillationDifficultyTier
  difficulty_note?: string
  style_tags?: string[]
  strengths?: string[]
  weak_or_brief_areas?: string[]
}

export interface TopicRoutingCandidate {
  material_id: number
  chapter_id?: number | null
  title: string
  chapter_title?: string
  difficulty_tier: DistillationDifficultyTier
  best_for?: string
  reason?: string
}

export interface TopicRoutingEntry {
  topic: string
  recommended_sources: TopicRoutingCandidate[]
}

export interface PerspectiveTensionViewpoint {
  material_id: number
  title: string
  angle: string
}

export interface PerspectiveTension {
  topic: string
  viewpoints: PerspectiveTensionViewpoint[]
  synthesis?: string
}

export interface FolderSynthesis {
  collection_mode?: FolderCollectionMode
  source_profiles?: FolderSourceProfile[]
  topic_routing_map?: TopicRoutingEntry[]
  perspectives_and_tensions?: PerspectiveTension[]
  summary_index?: string
  mental_models?: Array<Record<string, unknown>>
  concept_chain?: string[]
  honest_limits?: string[]
}

export interface MaterialDistillationOverview {
  material_id: number
  title: string
  ready: boolean
  book: Record<string, unknown> | null
  document?: Record<string, unknown> | null
  exam: Record<string, unknown> | null
  chapters: Array<Record<string, unknown>>
  progress?: MaterialDistillationProgress
  upgrade_info?: MaterialDistillationUpgradeInfo | null
  difficulty_profile?: DifficultyProfile | null
  book_skeleton?: (Record<string, unknown> & { difficulty_profile?: DifficultyProfile | null }) | null
  document_skeleton?: (Record<string, unknown> & { difficulty_profile?: DifficultyProfile | null }) | null
}

export interface FolderDistillationMember {
  material_id: number
  title: string
  status: 'completed' | 'running' | 'queued' | 'scanned' | 'idle' | string
  summary_index: string
  chapters_distilled: number
  has_book_skeleton: boolean
}

export interface FolderDistillationOverview {
  folder_path: string
  ready: boolean
  folder: {
    id: number
    folder_path: string
    status: string
    summary_index: string
    payload: Record<string, unknown>
    updated_at: string | null
  } | null
  folder_synthesis?: FolderSynthesis | null
  progress: {
    status: 'completed' | 'running' | 'queued' | 'partial' | 'idle' | string
    percent: number
    total_materials: number
    distilled_materials: number
    running_count: number
    queued_count: number
    folder_synthesis_status: string
    label: string
    detail: string
    can_trigger: boolean
    is_active: boolean
  }
  materials: FolderDistillationMember[]
}

export async function getDistillationUpgradeStatus(): Promise<DistillationUpgradeStatus> {
  return apiFetch<DistillationUpgradeStatus>('/api/materials/distillation/upgrade-status', {
    quiet: true,
  })
}

export async function triggerLegacyDistillationUpgrade(
  materialId?: number,
): Promise<DistillationUpgradeTriggerResult> {
  return apiFetch<DistillationUpgradeTriggerResult>('/api/materials/distillation/upgrade-legacy', {
    method: 'POST',
    body: JSON.stringify(materialId != null ? { material_id: materialId } : {}),
  })
}

export async function getMaterialDistillation(
  materialId: number,
): Promise<MaterialDistillationOverview> {
  return apiFetch<MaterialDistillationOverview>(`/api/materials/${materialId}/distillation`)
}

export async function triggerMaterialDistillation(
  materialId: number,
  chapterId?: number,
): Promise<MaterialDistillationOverview & { queued_count: number }> {
  return apiFetch<MaterialDistillationOverview & { queued_count: number }>(
    `/api/materials/${materialId}/distillation/trigger`,
    {
      method: 'POST',
      body: JSON.stringify(chapterId != null ? { chapter_id: chapterId } : {}),
    },
  )
}

export async function cancelMaterialDistillation(
  materialId: number,
  chapterId?: number,
): Promise<MaterialDistillationOverview & { cancelled_count: number }> {
  return apiFetch<MaterialDistillationOverview & { cancelled_count: number }>(
    `/api/materials/${materialId}/distillation/cancel`,
    {
      method: 'POST',
      body: JSON.stringify(chapterId != null ? { chapter_id: chapterId } : {}),
    },
  )
}

export async function disableMaterialDistillation(
  materialId: number,
  chapterId?: number,
): Promise<MaterialDistillationOverview & { cancelled_count: number; disabled_count: number }> {
  return apiFetch<MaterialDistillationOverview & { cancelled_count: number; disabled_count: number }>(
    `/api/materials/${materialId}/distillation/disable`,
    {
      method: 'POST',
      body: JSON.stringify(chapterId != null ? { chapter_id: chapterId } : {}),
    },
  )
}

export async function exportMaterialDistillationSkill(
  materialId: number,
  fallbackFilename?: string,
): Promise<string> {
  return apiDownloadTextFile(
    `/api/materials/${materialId}/distillation/export-skill`,
    fallbackFilename || `material-${materialId}-SKILL.md`,
  )
}

export async function getFolderDistillation(
  folderPath: string,
): Promise<FolderDistillationOverview> {
  return apiFetch<FolderDistillationOverview>(
    `/api/materials/folders/distillation?folder=${encodeURIComponent(folderPath)}`,
  )
}

export async function triggerFolderDistillation(
  folderPath: string,
): Promise<FolderDistillationOverview & { queued_count: number }> {
  return apiFetch<FolderDistillationOverview & { queued_count: number }>(
    '/api/materials/folders/distillation/trigger',
    {
      method: 'POST',
      body: JSON.stringify({ folder_path: folderPath }),
    },
  )
}

export async function cancelFolderDistillation(
  folderPath: string,
): Promise<FolderDistillationOverview & { cancelled_count: number }> {
  return apiFetch<FolderDistillationOverview & { cancelled_count: number }>(
    '/api/materials/folders/distillation/cancel',
    {
      method: 'POST',
      body: JSON.stringify({ folder_path: folderPath }),
    },
  )
}

export async function exportFolderDistillationSkill(
  folderPath: string,
  fallbackFilename?: string,
): Promise<string> {
  return apiDownloadTextFile(
    `/api/materials/folders/distillation/export-skill?folder=${encodeURIComponent(folderPath)}`,
    fallbackFilename || 'folder-SKILL.md',
  )
}

export type MaterialSortMode =
  | 'name_asc'
  | 'name_desc'
  | 'updated_desc'
  | 'updated_asc'
  | 'created_desc'
  | 'created_asc'

export interface MaterialSortPreferences {
  default_sort: MaterialSortMode
  folder_sorts: Record<string, MaterialSortMode>
}

export async function getMaterialSortPreferences(): Promise<MaterialSortPreferences> {
  return apiFetch<MaterialSortPreferences>('/api/materials/sort-preferences')
}

export async function updateMaterialSortPreference(
  folderPath: string,
  sortMode: MaterialSortMode | 'inherit' | null,
): Promise<MaterialSortPreferences> {
  return apiFetch<MaterialSortPreferences>('/api/materials/sort-preferences', {
    method: 'PUT',
    body: JSON.stringify({
      folder_path: folderPath,
      sort_mode: sortMode,
    }),
  })
}

export async function remapMaterialSortPreferences(
  oldPath: string,
  newPath: string | null,
): Promise<MaterialSortPreferences> {
  return apiFetch<MaterialSortPreferences>('/api/materials/sort-preferences/remap', {
    method: 'POST',
    body: JSON.stringify({
      old_path: oldPath,
      new_path: newPath,
    }),
  })
}

export interface AutoFileMovedItem {
  material_id: number
  leaf_title: string
  file_type: string
  old_title: string
  new_title: string
  target_folder: string
  old_role: string
  new_role: string
  confidence: number
  reason: string
  reverted?: boolean
}

export interface AutoFileBatchResponse {
  batch_id: string | null
  status: 'applied' | 'skipped' | 'disabled' | 'no_changes' | 'reverted'
  moved: AutoFileMovedItem[]
  skipped_count: number
  created_at?: string | null
}

export interface AutoFileUndoResponse {
  ok: boolean
  batch_id: string
  status: string
  restored_ids: number[]
  skipped_ids: number[]
}

export async function autoFileMaterials(
  materialIds: number[],
  options?: { force?: boolean },
): Promise<AutoFileBatchResponse> {
  return apiFetch<AutoFileBatchResponse>('/api/materials/auto-file', {
    method: 'POST',
    body: JSON.stringify({
      material_ids: materialIds,
      force: Boolean(options?.force),
    }),
  })
}

export async function undoAutoFileMaterials(
  batchId: string,
  materialId?: number,
): Promise<AutoFileUndoResponse> {
  return apiFetch<AutoFileUndoResponse>(`/api/materials/auto-file/${encodeURIComponent(batchId)}/undo`, {
    method: 'POST',
    body: JSON.stringify(materialId != null ? { material_id: materialId } : {}),
  })
}
