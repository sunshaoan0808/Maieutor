import { useState } from 'react'
import { useLiveQuery } from 'dexie-react-hooks'
import { ChevronDown, ChevronUp, Cloud, Copy, Laptop } from 'lucide-react'
import { Badge, Button, Dialog, Empty, Notice, toast } from '../../ui'
import { db as activeDb, type ModuleName } from '../../db/studyDb'
import { syncEngine } from '../../sync/SyncEngine'
import { useShell } from '../../app/shell/shellStore'
import { formatStamp } from '../../lib/dates'
import s from './conflict.module.css'

type SyncConflict = Record<string, unknown> & {
  _localId: string
  _conflictAt: string | null
  _conflictServerData: string | null
  _conflictOpType?: string
}

interface ConflictEntry {
  module: ModuleName
  item: SyncConflict
  server: Record<string, unknown> | null
}

interface NoteDiffSummary {
  localChars: number
  serverChars: number
  charDelta: number
  hasBodyDiff: boolean
  firstDiffLine: number
  localExcerpt: string[]
  serverExcerpt: string[]
  localExtraLines: number
  serverExtraLines: number
}

const MAX_DIFF_LINES = 6

const asText = (v: unknown, fallback = '') => (typeof v === 'string' && v.trim() ? v.trim() : fallback)
const asRawText = (v: unknown) => (typeof v === 'string' ? v : '')

function buildNoteDiff(localText: string, serverText: string): NoteDiffSummary {
  const localLines = localText ? localText.split(/\r?\n/) : []
  const serverLines = serverText ? serverText.split(/\r?\n/) : []
  let prefix = 0
  const minLen = Math.min(localLines.length, serverLines.length)
  while (prefix < minLen && localLines[prefix] === serverLines[prefix]) {
    prefix += 1
  }
  let suffix = 0
  while (
    suffix < localLines.length - prefix &&
    suffix < serverLines.length - prefix &&
    localLines[localLines.length - 1 - suffix] === serverLines[serverLines.length - 1 - suffix]
  ) {
    suffix += 1
  }
  const localChanged = localLines.slice(prefix, localLines.length - suffix)
  const serverChanged = serverLines.slice(prefix, serverLines.length - suffix)
  const hasBodyDiff = localText !== serverText
  return {
    localChars: localText.length,
    serverChars: serverText.length,
    charDelta: localText.length - serverText.length,
    hasBodyDiff,
    firstDiffLine: prefix + 1,
    localExcerpt: localChanged.slice(0, MAX_DIFF_LINES),
    serverExcerpt: serverChanged.slice(0, MAX_DIFF_LINES),
    localExtraLines: Math.max(0, localChanged.length - MAX_DIFF_LINES),
    serverExtraLines: Math.max(0, serverChanged.length - MAX_DIFF_LINES),
  }
}

const MODULE_META: Record<ModuleName, { label: string; title: (item: SyncConflict) => string }> = {
  notes: { label: '笔记', title: i => asText(i.title, '未命名笔记') },
  goals: { label: '目标', title: i => asText(i.title, '未命名目标') },
  goalTasks: { label: '任务', title: i => asText(i.title, '未命名任务') },
  ankiCards: { label: '记忆卡', title: i => asText(i.front, '未命名记忆卡') },
  wrongQuestions: { label: '错题', title: i => asText(i.content, '未命名错题') },
}

function parseServer(value: string | null): Record<string, unknown> | null {
  if (!value) return null
  try {
    const parsed = JSON.parse(value)
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null
  } catch {
    return null
  }
}

function preview(item: Record<string, unknown>, module: ModuleName): string {
  const primary = module === 'ankiCards' ? asText(item.front) : module === 'wrongQuestions' ? asText(item.content) : asText(item.title)
  const body =
    module === 'notes' ? asText(item.content) : module === 'ankiCards' ? asText(item.back) : asText(item.description ?? item.explanation)
  return [primary, body].filter(Boolean).join('：') || '无可预览内容'
}

function when(value: string | null): string {
  if (!value) return '刚刚'
  return formatStamp(value)
}

export function ConflictDialog() {
  const open = useShell(st => st.conflictsOpen)
  const setOpen = useShell(st => st.setConflictsOpen)
  const db = activeDb
  const conflicts =
    useLiveQuery(async (): Promise<ConflictEntry[]> => {
      const modules = Object.keys(MODULE_META) as ModuleName[]
      const rows = await Promise.all(
        modules.map(async module => {
          const list = (await db.table(module).toArray()) as SyncConflict[]
          return list
            .filter(r => r._syncStatus === 'conflicted')
            .map(r => ({ module, item: r, server: parseServer(r._conflictServerData) }))
        }),
      )
      return rows.flat()
    }, [db]) ?? []
  const [busy, setBusy] = useState<string | null>(null)
  const [expandedNotes, setExpandedNotes] = useState<Record<string, boolean>>({})

  const toggleNotePreview = (key: string) => {
    setExpandedNotes(prev => ({ ...prev, [key]: !prev[key] }))
  }

  const copyLocalBackup = (item: SyncConflict) => {
    const title = asText(item.title)
    const content = asRawText(item.content)
    const backup = title && content ? `# ${title}\n\n${content}` : content || title
    if (!backup) {
      toast.warning('本机暂无可复制的笔记内容')
      return
    }
    const writeText = navigator.clipboard?.writeText
    if (!writeText) {
      toast.error('复制失败，请展开全文手动复制')
      return
    }
    void writeText
      .call(navigator.clipboard, backup)
      .then(() => toast.success('已复制本机笔记备份'))
      .catch(() => toast.error('复制失败，请展开全文手动复制'))
  }

  const resolve = async (module: ModuleName, localId: string, strategy: 'keep_local' | 'use_server') => {
    const key = `${module}:${localId}:${strategy}`
    setBusy(key)
    try {
      await syncEngine.resolveConflict(module, localId, strategy)
      toast.success(strategy === 'keep_local' ? '已保留本机版本，正在同步' : '已采用云端版本')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '冲突处理失败，请重试')
    } finally {
      setBusy(null)
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={setOpen}
      width={46}
      title={`处理同步冲突${conflicts.length ? `（${conflicts.length}）` : ''}`}
      description="同一条内容在本机离线期间和云端都被修改过。系统没有自动覆盖任何一边，请逐条决定保留哪个版本。"
    >
      {conflicts.length === 0 ? (
        <Empty icon={<Cloud />} title="没有待处理的同步冲突" body="本机和云端已经一致。" />
      ) : (
        <>
          <Notice tone="warning" className={s.notice}>
            采用云端版本会丢弃这条内容在本机的未同步修改。
          </Notice>
          <ul className={s.list} role="list">
            {conflicts.map(({ module, item, server }) => {
              const meta = MODULE_META[module]
              const key = `${module}:${item._localId}`
              const localDelete = item._conflictOpType === 'delete'
              const isNote = module === 'notes'
              const localNoteContent = isNote ? asRawText(item.content) : ''
              const serverNoteContent = isNote && server && !server.__deleted ? asRawText(server.content) : ''
              const noteDiff = isNote ? buildNoteDiff(localNoteContent, serverNoteContent) : null
              const noteExpanded = Boolean(expandedNotes[key])
              return (
                <li key={key} className={s.item}>
                  <div className={s.head}>
                    <Badge tone="evidence">{meta.label}</Badge>
                    <span className={s.title}>{meta.title(item)}</span>
                    <span className={s.when}>发现于 {when(item._conflictAt)}</span>
                  </div>
                  <div className={s.compare}>
                    <div className={s.side}>
                      <span className={s.sideLabel}>
                        <Laptop aria-hidden />
                        {localDelete ? '本机操作：删除这条记录' : '本机未同步版本'}
                      </span>
                      <p className={s.sideBody}>{preview(item, module)}</p>
                    </div>
                    <div className={s.side}>
                      <span className={s.sideLabel}>
                        <Cloud aria-hidden />
                        云端版本
                      </span>
                      <p className={s.sideBody}>
                        {server?.__deleted
                          ? '云端已删除这条记录'
                          : server
                            ? preview(server, module)
                            : '云端摘要暂不可用，请先重试同步再处理。'}
                      </p>
                    </div>
                  </div>
                  {isNote && noteDiff && (
                    <div className={s.noteTools}>
                      <span className={s.noteMeta}>
                        {`本机 ${noteDiff.localChars} 字 / 云端 ${server && !server.__deleted ? noteDiff.serverChars : 0} 字`}
                        {server && !server.__deleted
                          ? noteDiff.hasBodyDiff
                            ? ` · 第 ${noteDiff.firstDiffLine} 行起有差异`
                            : ' · 正文一致'
                          : ''}
                      </span>
                      <div className={s.noteToolButtons}>
                        <Button
                          size="sm"
                          variant="ghost"
                          icon={noteExpanded ? <ChevronUp /> : <ChevronDown />}
                          aria-expanded={noteExpanded}
                          onClick={() => toggleNotePreview(key)}
                        >
                          {noteExpanded ? '收起全文对比' : '展开全文对比'}
                        </Button>
                        {!localDelete && (
                          <Button
                            size="sm"
                            variant="ghost"
                            icon={<Copy />}
                            onClick={() => copyLocalBackup(item)}
                          >
                            复制本机内容备份
                          </Button>
                        )}
                      </div>
                    </div>
                  )}
                  {isNote && noteDiff && noteExpanded && (
                    <div className={s.fullPanel}>
                      {!localDelete && server && !server.__deleted && noteDiff.hasBodyDiff && (
                        <div className={s.diffBox}>
                          <span className={s.diffTitle}>
                            {`差异片段（第 ${noteDiff.firstDiffLine} 行起${
                              noteDiff.charDelta === 0
                                ? ''
                                : noteDiff.charDelta > 0
                                  ? `，本机多 ${noteDiff.charDelta} 字`
                                  : `，云端多 ${Math.abs(noteDiff.charDelta)} 字`
                            }）`}
                          </span>
                          <div className={s.diffCols}>
                            <div className={s.diffCol} data-side="local">
                              <span className={s.diffColLabel}>本机差异片段</span>
                              <pre className={s.diffPre}>
                                {noteDiff.localExcerpt.length > 0 ? noteDiff.localExcerpt.join('\n') : '（此处已删去）'}
                                {noteDiff.localExtraLines > 0 ? `\n… 另有 ${noteDiff.localExtraLines} 行差异` : ''}
                              </pre>
                            </div>
                            <div className={s.diffCol} data-side="server">
                              <span className={s.diffColLabel}>云端差异片段</span>
                              <pre className={s.diffPre}>
                                {noteDiff.serverExcerpt.length > 0 ? noteDiff.serverExcerpt.join('\n') : '（此处无内容）'}
                                {noteDiff.serverExtraLines > 0 ? `\n… 另有 ${noteDiff.serverExtraLines} 行差异` : ''}
                              </pre>
                            </div>
                          </div>
                        </div>
                      )}
                      <div className={s.fullCompare}>
                        <div className={s.fullSide}>
                          <span className={s.fullSideLabel}>{`本机全文（${noteDiff.localChars} 字）`}</span>
                          <pre className={s.fullBody}>
                            {localDelete ? '本机操作：删除这条记录' : localNoteContent || '（正文为空）'}
                          </pre>
                        </div>
                        <div className={s.fullSide}>
                          <span className={s.fullSideLabel}>
                            {`云端全文（${server && !server.__deleted ? noteDiff.serverChars : 0} 字）`}
                          </span>
                          <pre className={s.fullBody}>
                            {server?.__deleted
                              ? '云端已删除这条记录'
                              : server
                                ? serverNoteContent || '（正文为空）'
                                : '云端全文暂不可用，请先重试同步再处理。'}
                          </pre>
                        </div>
                      </div>
                    </div>
                  )}
                  <div className={s.actions}>
                    <Button
                      variant="primary"
                      size="sm"
                      loading={busy === `${key}:keep_local`}
                      disabled={busy !== null && busy !== `${key}:keep_local`}
                      onClick={() => void resolve(module, item._localId, 'keep_local')}
                    >
                      {localDelete ? '继续删除云端记录' : server?.__deleted ? '用本机内容重新创建' : '保留本机并同步'}
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      loading={busy === `${key}:use_server`}
                      disabled={busy !== null && busy !== `${key}:use_server`}
                      onClick={() => void resolve(module, item._localId, 'use_server')}
                    >
                      采用云端版本
                    </Button>
                  </div>
                </li>
              )
            })}
          </ul>
        </>
      )}
    </Dialog>
  )
}
