import { apiFetch } from '../../services/apiClient'

/** 一条下课后群聊消息；action 是舞台动作描写，按斜体渲染。 */
export interface GroupChatLine {
  speaker: string
  text: string
  kind?: 'speech' | 'action'
}

/** GET /api/lessons/chapters/{chapterId}/groupchat 的响应。 */
export interface ChapterGroupChat {
  chapter_id: number
  title: string
  ready: boolean
  lines: GroupChatLine[]
  generated_at: string | null
}

/**
 * 只读拉取某一章的「下课后群聊」。
 * 没有生成过时后端返回 ready=false + 空 lines（不触发生成），前端据此显示空态。
 */
export async function getChapterGroupChat(chapterId: number): Promise<ChapterGroupChat> {
  return await apiFetch<ChapterGroupChat>(`/api/lessons/chapters/${chapterId}/groupchat`)
}
