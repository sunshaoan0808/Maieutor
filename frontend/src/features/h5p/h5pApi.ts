import { apiFetch } from '../../services/apiClient'
import type { H5PChapterListResponse, H5PPackageDetail } from './types'

const BASE = '/api/h5p'

export async function getChapterH5P(chapterId: number): Promise<H5PChapterListResponse> {
  return apiFetch<H5PChapterListResponse>(`${BASE}/chapters/${chapterId}`)
}

export async function getH5P(id: number): Promise<H5PPackageDetail> {
  return apiFetch<H5PPackageDetail>(`${BASE}/${id}`)
}

export async function generateH5P(chapterId: number): Promise<H5PPackageDetail> {
  return apiFetch<H5PPackageDetail>(`${BASE}/chapters/${chapterId}/generate`, {
    method: 'POST',
  })
}

export async function uploadH5P(chapterId: number, file: File): Promise<H5PPackageDetail> {
  const form = new FormData()
  form.append('file', file)
  return apiFetch<H5PPackageDetail>(`${BASE}/chapters/${chapterId}/upload`, {
    method: 'POST',
    body: form,
  })
}

export async function deleteH5P(id: number): Promise<{ ok: true }> {
  return apiFetch<{ ok: true }>(`${BASE}/${id}`, {
    method: 'DELETE',
  })
}
