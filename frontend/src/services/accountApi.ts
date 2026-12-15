import { apiFetch } from './apiClient'

export interface AccountExportJob {
  id: number
  status: 'pending' | 'running' | 'ready' | 'failed' | 'expired'
  size_bytes: number | null
  error: string | null
  created_at: string
  finished_at: string | null
  expires_at: string | null
}

export interface AccountDeletionResponse {
  deletion_id: string
  status: 'cleanup_pending' | 'completed'
}

export const accountApi = {
  deleteAccount: (password: string, confirmUsername: string) =>
    apiFetch<AccountDeletionResponse>('/api/account/delete', {
      method: 'POST', body: JSON.stringify({ password, confirm_username: confirmUsername }),
    }),
  listExports: () => apiFetch<AccountExportJob[]>('/api/account/export'),
  startExport: () => apiFetch<AccountExportJob>('/api/account/export', {
    method: 'POST', body: JSON.stringify({ kind: 'account' }),
  }),
  startStudyVaultExport: () => apiFetch<AccountExportJob>('/api/account/export', {
    method: 'POST', body: JSON.stringify({ kind: 'study_vault' }),
  }),
  startKnowledgeWikiExport: () => apiFetch<AccountExportJob>('/api/account/export', {
    method: 'POST', body: JSON.stringify({ kind: 'knowledge_wiki' }),
  }),
  async downloadExport(jobId: number, filenamePrefix = 'maieutor-export'): Promise<void> {
    const response = await fetch('/api/account/export/' + encodeURIComponent(jobId) + '/download', {
      credentials: 'include', cache: 'no-store',
    })
    if (!response.ok) throw new Error('导出文件不存在或已过期')
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    try {
      const link = document.createElement('a')
      link.href = url
      link.download = filenamePrefix + '-' + new Date().toISOString().slice(0, 10).replace(/-/g, '') + '.zip'
      document.body.appendChild(link)
      link.click()
      link.remove()
    } finally {
      URL.revokeObjectURL(url)
    }
  },
}
