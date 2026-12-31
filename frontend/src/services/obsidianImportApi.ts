import { apiFetch } from './apiClient'

export async function getObsidianCapabilities(): Promise<{ vault_sync: boolean; file_import: boolean; vault_schedules?: boolean }> {
  return apiFetch('/api/obsidian/capabilities')
}

export interface ObsidianImportResult {
  title: string
  content: string
  images_uploaded: number
  warnings: string[]
}

export interface ObsidianVaultConflict {
  note_id: number
  title: string
  source_path: string
}

export interface ObsidianVaultFailure {
  source_path: string
  reason: string
}

export interface ObsidianVaultSchedule {
  connection_id: string
  display_name: string
  status: 'active' | 'paused' | 'revoked' | 'expired'
  interval_minutes: 30 | 60
  running: boolean
  next_run_at: string | null
  last_success_at: string | null
  last_summary: { created: number; updated: number; conflicted: number } | null
  last_error_code: 'vault_unavailable' | 'partial_scan' | 'sync_failed' | null
}

const schedulesUrl = '/api/obsidian/sync-vault/schedules'

export const listObsidianVaultSchedules = () => apiFetch<ObsidianVaultSchedule[]>(schedulesUrl)
export const enrollObsidianVault = (vaultRef: string, interval: 30 | 60) =>
  apiFetch<ObsidianVaultSchedule>(schedulesUrl, {
    method: 'POST', body: JSON.stringify({ vault_ref: vaultRef, interval_minutes: interval, consent: true }),
  })

export const controlObsidianVaultSchedule = (id: string, action: string, interval?: 30 | 60) =>
  apiFetch<ObsidianVaultSchedule>(`${schedulesUrl}/${encodeURIComponent(id)}/actions`, {
    method: 'POST', body: JSON.stringify({ action, interval_minutes: interval }),
  })

export interface ObsidianVaultSyncResult {
  scanned: number
  created: number
  updated: number
  skipped: number
  failed: number
  truncated: boolean
  renamed: number
  missing: number
  conflicted: number
  conflicts: ObsidianVaultConflict[]
  failures: ObsidianVaultFailure[]
}

export interface ObsidianVaultConflictResolution {
  ok: boolean
  note_id: number
  strategy: 'keep_local' | 'use_vault'
  title: string
  source_path: string
}

export async function importObsidianNote(
  mdFile: File,
  attachments: File[],
  title?: string,
): Promise<ObsidianImportResult | null> {
  const form = new FormData()
  form.append('md_file', mdFile)
  for (const a of attachments) form.append('attachments', a)
  if (title) form.append('title', title)
  try {
    return await apiFetch<ObsidianImportResult>('/api/obsidian/import', { method: 'POST', body: form })
  } catch {
    return null
  }
}

export async function syncObsidianVault(vaultPath: string): Promise<ObsidianVaultSyncResult | null> {
  try {
    return await apiFetch<ObsidianVaultSyncResult>('/api/obsidian/sync-vault', {
      method: 'POST',
      body: JSON.stringify({ vault_path: vaultPath }),
    })
  } catch {
    return null
  }
}

export interface KnowledgeWikiVaultSyncRequest {
  vault_path: string
  subdir?: string
  dry_run: boolean
}

export interface KnowledgeWikiVaultFileAction {
  path: string
  action: 'created' | 'updated' | 'skipped'
}

export interface KnowledgeWikiVaultSyncResult {
  vault_dir: string
  dry_run: boolean
  created: number
  updated: number
  skipped: number
  stale: number
  files: KnowledgeWikiVaultFileAction[]
}

export async function syncKnowledgeWikiVault(
  request: KnowledgeWikiVaultSyncRequest,
): Promise<KnowledgeWikiVaultSyncResult | null> {
  const payload: KnowledgeWikiVaultSyncRequest = {
    vault_path: request.vault_path,
    dry_run: request.dry_run,
  }
  const subdir = request.subdir?.trim()
  if (subdir) payload.subdir = subdir
  try {
    return await apiFetch<KnowledgeWikiVaultSyncResult>('/api/knowledge-wiki/vault-sync', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  } catch {
    return null
  }
}

export async function resolveObsidianVaultConflict(
  noteId: number,
  strategy: 'keep_local' | 'use_vault',
): Promise<ObsidianVaultConflictResolution | null> {
  try {
    return await apiFetch<ObsidianVaultConflictResolution>(
      `/api/obsidian/sync-vault/conflicts/${noteId}/resolve`,
      {
        method: 'POST',
        body: JSON.stringify({ strategy }),
      },
    )
  } catch {
    return null
  }
}
