import { ApiRequestError, apiFetch } from './apiClient'

/** One line in the after-class companion chatter. */
export interface WrapupGroupLine {
  speaker: string
  text: string
}

/**
 * 结课三件套：第一人称错因自传 + 同伴课后聊聊 + 下回续接点。
 * 一份数据一次生成，同一章同一用户只有一份（重生成原地覆盖）。
 */
export interface LessonWrapup {
  id: number
  chapter_id: number
  diary_md: string
  group_lines: WrapupGroupLine[]
  next_hook: string
  /** 续接点没在原始材料里找到出处时为 true（内容仍可用，只是标注）。 */
  degraded: boolean
  created_at: string | null
  updated_at: string | null
}

/** 没生成过时后端返回 404，这里翻译成 null，由界面决定要不要提示生成。 */
export async function getChapterWrapup(chapterId: number): Promise<LessonWrapup | null> {
  try {
    return await apiFetch<LessonWrapup>(`/api/lessons/chapters/${chapterId}/wrapup`)
  } catch (error) {
    if (error instanceof ApiRequestError && error.status === 404) return null
    throw error
  }
}

/** force=true 时原地重生成（同一行 id 不变）。 */
export async function generateChapterWrapup(
  chapterId: number,
  force = false,
): Promise<LessonWrapup> {
  const query = force ? '?force=true' : ''
  return await apiFetch<LessonWrapup>(`/api/lessons/chapters/${chapterId}/wrapup${query}`, {
    method: 'POST',
  })
}
