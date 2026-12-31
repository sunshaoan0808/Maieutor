type TaskSourceLike = {
  material_id?: number | null
  chapter_id?: number | null
  chapter_title?: string | null
  source_ref?: Record<string, unknown> | null
}

export function taskSourceRef(task: TaskSourceLike) {
  const sr = task.source_ref ?? null
  const mid = Number(sr?.material_id ?? task.material_id)
  if (!Number.isSafeInteger(mid) || mid <= 0) return null
  const cid = Number(sr?.chapter_id ?? task.chapter_id)
  const page = Number(sr?.page)
  const q = new URLSearchParams({ id: String(mid) })
  if (Number.isSafeInteger(cid) && cid > 0) q.set('chapter', String(cid))
  return {
    to: `/materials?${q.toString()}`,
    page: Number.isSafeInteger(page) && page > 0 ? page : null,
  }
}

export function taskSourceText(task: TaskSourceLike): string {
  const ref = taskSourceRef(task)
  if (!ref) return ''
  return ref.page ? `回到原文 · 第 ${ref.page} 页` : '回到原文'
}
