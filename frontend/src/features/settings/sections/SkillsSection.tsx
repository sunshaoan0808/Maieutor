import { useRef, useState, type DragEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Edit3, FileUp, Plus, Save, ShieldCheck, Trash2, X } from 'lucide-react'
import { Button, Confirm, toast } from '../../../ui'
import { getApiErrorMessage } from '../../../services/apiClient'
import {
  createChatSkill, deleteChatSkill, getChatSkills, updateChatSkill,
  type ChatSkillItem, type SkillInput,
} from '../../../services/chatSkillsApi'
import { MAX_SKILL_IMPORT_BYTES, parseSkillFileContent } from './skillImport'
import s from './skills.module.css'

const EMPTY: SkillInput = { slug: '', name: '', description: '', instructions: '', enabled: true }
const KEY = ['chat-skills', 'user-catalog'] as const

export function SkillsSection() {
  const query = useQuery({ queryKey: KEY, queryFn: getChatSkills, staleTime: 15_000 })
  const qc = useQueryClient()
  const [editing, setEditing] = useState<ChatSkillItem | 'new' | null>(null)
  const [draft, setDraft] = useState<SkillInput>(EMPTY)
  const [busy, setBusy] = useState(false)
  const [deleting, setDeleting] = useState<ChatSkillItem | null>(null)
  const [showBuiltin, setShowBuiltin] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const importInputRef = useRef<HTMLInputElement | null>(null)

  const handleImportFile = async (file: File | null | undefined) => {
    if (!file) return
    if (file.size > MAX_SKILL_IMPORT_BYTES) {
      toast.error('Skill 文件不能超过 200 KB')
      return
    }
    try {
      const text = await file.text()
      const parsed = parseSkillFileContent(file.name, text)
      setEditing('new')
      setDraft(parsed.draft)
      if (parsed.warnings.length > 0) {
        toast.warning('已解析 Skill，请核对后保存', { description: parsed.warnings.join('；') })
      } else {
        toast.success('已从文件载入 Skill，请审核后保存')
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '导入 Skill 文件失败')
    }
  }

  const onDropFile = (event: DragEvent) => {
    event.preventDefault()
    setDragging(false)
    const file = event.dataTransfer.files?.[0]
    void handleImportFile(file)
  }

  const openEdit = (skill: ChatSkillItem | 'new') => {
    setEditing(skill)
    setDraft(skill === 'new' ? EMPTY : {
      slug: skill.slug, name: skill.name, description: skill.description,
      instructions: skill.instructions, enabled: skill.enabled,
    })
  }
  const reload = async () => { await qc.invalidateQueries({ queryKey: KEY }) }

  const save = async () => {
    if (!editing || busy) return
    setBusy(true)
    try {
      if (editing === 'new') await createChatSkill(draft)
      else await updateChatSkill(Number(editing.id.slice(7)), {
        ...draft, expected_revision: editing.revision,
      })
      await reload()
      setEditing(null)
      toast.success('聊天 Skill 已保存')
    } catch (error) { toast.error(getApiErrorMessage(error, '保存 Skill 失败')) }
    finally { setBusy(false) }
  }
  const toggle = async (skill: ChatSkillItem) => {
    if (busy) return
    setBusy(true)
    try {
      await updateChatSkill(Number(skill.id.slice(7)), {
        expected_revision: skill.revision, enabled: !skill.enabled,
      })
      await reload()
      toast.success(skill.enabled ? 'Skill 已停用' : 'Skill 已启用')
    } catch (error) { toast.error(getApiErrorMessage(error, '修改状态失败')) }
    finally { setBusy(false) }
  }
  const remove = async () => {
    if (!deleting || busy) return
    setBusy(true)
    try {
      await deleteChatSkill(Number(deleting.id.slice(7)), deleting.revision)
      await reload()
      setDeleting(null)
      if (editing !== 'new' && editing?.id === deleting.id) setEditing(null)
      toast.success('已删除自定义 Skill')
    } catch (error) { toast.error(getApiErrorMessage(error, '删除失败')); throw error }
    finally { setBusy(false) }
  }

  const items = query.data?.items ?? []
  const builtins = items.filter(item => item.source === 'builtin')
  const customs = items.filter(item => item.source === 'custom')

  return (
    <section className={s.page} aria-label="聊天 Skill 管理">
      <div className={s.info}>
        <ShieldCheck size={19} />
        <p>Skill 是聊天中的可复用操作指引。输入 <strong>/</strong> 即可选择，启用后会引导教练按指定流程回答。自定义 Skill 默认只允许读取本人授权的数据，不提供任意脚本执行或自动写入权限。</p>
      </div>
      <div className={s.heading}>
        <div><h3>内置 Skill</h3><p>系统维护，可以查看但不能覆盖原有定义。</p></div>
      </div>
      <div className={s.cards}>
        {builtins.map(item => <article key={item.id} className={s.card}>
          <div className={s.cardTop}>
            <span className={s.command}>{item.command}</span>
            <span className={s.flag}>内置</span>
          </div>
          <strong>{item.name}</strong>
          <p>{item.description}</p>
          <button type="button" className={s.textLink}
            onClick={() => setShowBuiltin(showBuiltin === item.id ? null : item.id)}>
            {showBuiltin === item.id ? '收起指令' : '查看指令'}
          </button>
          {showBuiltin === item.id && <pre className={s.instructions}>{item.instructions}</pre>}
        </article>)}
      </div>

      <div className={s.heading}>
        <div><h3>我创建的 Skill</h3>
          <p>{customs.length} / {query.data?.max_custom ?? 30} · 仅在你的账号可见</p></div>
        <div className={s.headActions}>
          <input
            ref={importInputRef}
            type="file"
            accept=".md,.markdown,.txt,.json"
            hidden
            onChange={event => {
              void handleImportFile(event.target.files?.[0])
              event.target.value = ''
            }}
          />
          <Button size="sm" variant="ghost" disabled={busy || customs.length >= (query.data?.max_custom ?? 30)}
            onClick={() => importInputRef.current?.click()}><FileUp size={15}/> 导入文件</Button>
          <Button size="sm" variant="secondary" disabled={busy || Boolean(editing) || customs.length >= (query.data?.max_custom ?? 30)}
            onClick={() => openEdit('new')}><Plus size={15}/> 创建 Skill</Button>
        </div>
      </div>
      <div
        className={dragging ? `${s.dropzone} ${s.dropzoneActive}` : s.dropzone}
        onDragOver={event => {
          if (event.dataTransfer.types.includes('Files')) {
            event.preventDefault()
            setDragging(true)
          }
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDropFile}
      >
        <FileUp size={15} aria-hidden />
        <span>拖拽 <strong>SKILL.md</strong> / <strong>.md</strong> / <strong>.json</strong> 文件到此处，快速导入并预览确认</span>
      </div>
      {query.isError && <p role="alert">{getApiErrorMessage(query.error, '无法读取 Skill 列表')}</p>}
      {!query.isLoading && customs.length === 0 && !editing && <p className={s.empty}>还没有自定义 Skill。比如创建 /interview 让教练按你的标准模拟面试。</p>}
      <div className={s.cards}>
        {customs.map(item => <article key={item.id} className={s.card} data-disabled={!item.enabled || undefined}>
          <div className={s.cardTop}>
            <span className={s.command}>{item.command}</span>
            <span className={s.flag}>{item.enabled ? <><Check size={12}/> 已启用</> : '已停用'}</span>
          </div>
          <strong>{item.name}</strong><p>{item.description || '无描述'}</p>
          <div className={s.actions}>
            <button type="button" disabled={busy} onClick={() => openEdit(item)}><Edit3 size={14}/> 编辑</button>
            <button type="button" disabled={busy} onClick={() => void toggle(item)}>{item.enabled ? '停用' : '启用'}</button>
            <button type="button" disabled={busy} onClick={() => setDeleting(item)}><Trash2 size={14}/> 删除</button>
          </div>
        </article>)}
      </div>

      {editing && <div className={s.editor} aria-label="编辑聊天 Skill">
        <div className={s.heading}>
          <h3>{editing === 'new' ? '创建自定义 Skill' : '编辑 ' + editing.name}</h3>
          <button type="button" className={s.iconButton} onClick={() => setEditing(null)} aria-label="取消编辑"><X size={18}/></button>
        </div>
        <label>斜杠命令
          <div className={s.slug}><span>/</span><input required maxLength={32} pattern="[a-z][a-z0-9_-]{1,31}"
            value={draft.slug} placeholder="interview"
            onChange={event => setDraft({ ...draft, slug: event.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, '') })}/></div>
          <small>2–32 位小写字母、数字或 _ -；不能与 /roadmap 等内置指令重名。</small>
        </label>
        <label>显示名称
          <input required maxLength={100} value={draft.name} placeholder="模拟面试"
            onChange={event => setDraft({ ...draft, name: event.target.value })}/>
        </label>
        <label>用途说明
          <input maxLength={500} value={draft.description} placeholder="按真实岗位描述提问和反馈"
            onChange={event => setDraft({ ...draft, description: event.target.value })}/>
        </label>
        <label>执行指令（不支持脚本）
          <textarea rows={8} maxLength={6000} value={draft.instructions}
            placeholder="你是 AI 应用开发岗位的面试官。每次只问一道题，根据用户回答给出具体评价和改进建议。不要假设用户已经掌握。"
            onChange={event => setDraft({ ...draft, instructions: event.target.value })}/>
          <small>仅描述工作步骤、输出标准和互动方式。数据写入仍由原有界面确认。</small>
        </label>
        <label className={s.check}><input type="checkbox" checked={draft.enabled}
          onChange={event => setDraft({ ...draft, enabled: event.target.checked })}/>创建后在聊天 / 菜单中启用</label>
        <div className={s.formActions}>
          <Button size="sm" variant="secondary" onClick={() => setEditing(null)}>取消</Button>
          <Button size="sm" disabled={busy || !/^[a-z][a-z0-9_-]{1,31}$/.test(draft.slug) || !draft.name.trim() || draft.instructions.trim().length < 8}
            loading={busy} onClick={() => void save()}><Save size={14}/> 保存 Skill</Button>
        </div>
      </div>}
      <Confirm open={Boolean(deleting)} onOpenChange={value => !value && setDeleting(null)}
        tone="danger" title="删除自定义 Skill？"
        description={'删除 ' + (deleting?.command ?? '') + ' 后，聊天菜单中将不再显示。现有对话内容不会被删除。'}
        confirmLabel="确认删除" onConfirm={remove}/>
    </section>
  )
}
