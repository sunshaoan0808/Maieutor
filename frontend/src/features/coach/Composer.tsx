import { forwardRef, useEffect, useId, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowUp, AtSign, Check, ChevronDown, Cpu, ImagePlus, Square, X } from 'lucide-react'
import { IconButton, Popover, PopoverClose, toast } from '../../ui'
import { getAllProviders, AI_PROVIDERS_UPDATED_EVENT } from '../../services/aiSettingsApi'
import { getChatSkills } from '../../services/chatSkillsApi'
import { getProviderModels, getSelectableChatProviders, parseChatModelOverride } from './chatModelOptions'
import { qk } from '../../app/queryClient'
import { useShell } from '../../app/shell/shellStore'
import s from './coach.module.css'

const CHAT_SKILLS = [
  { id: 'roadmap', command: '/roadmap', name: '路线规划', description: '导入已有方案或与教练协作规划' },
  { id: 'review', command: '/review', name: '复习规划', description: '根据到期记录规划复习' },
  { id: 'plan', command: '/plan', name: '每日计划', description: '根据时间预算安排下一步' },
  { id: 'mindmap', command: '/mindmap', name: '思维导图', description: '将主题拆解为可渲染的层级思维导图' },
  { id: 'diagram', command: '/diagram', name: '原理图解', description: '绘制流程图、架构图或图文卡片' },
  { id: 'deepread', command: '/deepread', name: '原文精读', description: '拆解原文论点、假设、术语与逻辑链' },
  { id: 'feynman', command: '/feynman', name: '费曼检验', description: '用白话复述原理并揪出模糊跳步' },
  { id: 'socratic', command: '/socratic', name: '苏格拉底追问', description: '用最小脚手架问题引导自己推导' },
  { id: 'compare', command: '/compare', name: '概念对比', description: '对比易混概念的差异与适用场景' },
  { id: 'quiz', command: '/quiz', name: '递进自测', description: '出 3 道递进检验题并独立作答纠错' },
] as const

const MODEL_KEY = 'chat_model_override'
const MAX_IMAGE_BYTES = 5 * 1024 * 1024
// Formats every supported model provider accepts; the server checks the bytes too.
const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']

export interface ComposerSubmit {
  text: string
  images: string[]
  providerName?: string
  model?: string
  webSearch: boolean
  skillId?: string
}

export interface ComposerHandle {
  fill: (text: string) => void
  appendDraft: (fragment: string, sourceId: string) => boolean
  focus: () => void
}

export const Composer = forwardRef<
  ComposerHandle,
  {
    busy: boolean
    streaming: boolean
    onSubmit: (v: ComposerSubmit) => Promise<boolean> | boolean
    onStop: () => void
    context?: { label: string; onRemove: () => void; removeLabel?: string } | null
    placeholder?: string
    onImportRoadmap?: (text: string) => void
    conversationId?: number | null
    userId?: number
    compact?: boolean
  }
>(function Composer({ busy, streaming, onSubmit, onStop, context, placeholder, onImportRoadmap, conversationId, userId, compact }, ref) {
  const [text, setText] = useState('')
  const [activeSkillId, setActiveSkillId] = useState<string | null>(null)
  const lastConversationId = useRef(conversationId)
  const requestEpoch = useRef(0)
  const pending = useRef(false)
  const appended = useRef(new Set<string>())
  const lastAppend = useRef<{ source: string; before: string; after: string } | null>(null)
  const [pickerClosed, setPickerClosed] = useState(false)
  const [activeIndex, setActiveIndex] = useState(0)
  const id = useId()
  const skillCatalog = useQuery({ queryKey: ['chat-skills', 'user-catalog', userId], queryFn: getChatSkills, staleTime: 15_000 })
  const availableSkills = skillCatalog.data?.items.filter(skill => skill.enabled) ?? CHAT_SKILLS
  const slash = /^\/([a-z]*)$/i.exec(text.trim())
  const matches = slash ? availableSkills.filter(skill => skill.command.startsWith('/' + slash[1].toLowerCase())) : []
  useEffect(() => {
    if (skillCatalog.data && activeSkillId &&
      !skillCatalog.data.items.some(skill => skill.id === activeSkillId && skill.enabled)) {
      setActiveSkillId(null)
    }
  }, [skillCatalog.data, activeSkillId])
  const [images, setImages] = useState<string[]>([])
  const [dragging, setDragging] = useState(false)
  const pickerOpen = matches.length > 0 && !pickerClosed
  const highlighted = Math.min(activeIndex, matches.length - 1)
  const [model, setModel] = useState(() => localStorage.getItem(MODEL_KEY) || '__route__')
  const areaRef = useRef<HTMLTextAreaElement | null>(null)
  const fileRef = useRef<HTMLInputElement | null>(null)
  const openSettings = useShell(st => st.openSettings)
  const providers = useQuery({ queryKey: qk.providers, queryFn: getAllProviders, staleTime: 60_000 })

  useLayoutEffect(() => {
    const previous = lastConversationId.current
    lastConversationId.current = conversationId
    if (previous === conversationId || (previous == null && pending.current && conversationId != null)) return
    requestEpoch.current += 1
    pending.current = false
    appended.current.clear()
    lastAppend.current = null
    setText('')
    setImages([])
    setActiveSkillId(null)
    setActiveIndex(0)
    setPickerClosed(false)
  }, [conversationId])

  useEffect(() => {
    if (compact) areaRef.current?.focus()
  }, [compact])

  useImperativeHandle(ref, () => ({
    fill: v => {
      setPickerClosed(false)
      setActiveIndex(0)
      setText(v)
      requestAnimationFrame(() => {
        areaRef.current?.focus()
        areaRef.current?.setSelectionRange(v.length, v.length)
      })
    },
    appendDraft: (fragment, sourceId) => {
      if (!fragment.trim() || busy || pending.current || appended.current.has(sourceId)) return false
      const after = text.trim() ? text + '\n\n' + fragment.trim() : fragment.trim()
      appended.current.add(sourceId)
      lastAppend.current = { source: sourceId, before: text, after }
      setText(after)
      setPickerClosed(true)
      areaRef.current?.focus()
      return true
    },
    focus: () => areaRef.current?.focus(),
  }))

  // Keep in sync with the AI settings drawer.
  useEffect(() => {
    const onUpdate = () => void providers.refetch()
    window.addEventListener(AI_PROVIDERS_UPDATED_EVENT, onUpdate)
    return () => window.removeEventListener(AI_PROVIDERS_UPDATED_EVENT, onUpdate)
  }, [providers])

  const groups = useMemo(
    () =>
      getSelectableChatProviders(providers.data ?? [])
        .map(p => ({ name: p.provider_name, label: p.display_name, models: getProviderModels(p) }))
        .filter(g => g.models.length > 0),
    [providers.data],
  )
  const values = useMemo(() => new Set(['__route__', ...groups.flatMap(g => g.models.map(m => `${g.name}::${m}`))]), [groups])

  useEffect(() => {
    if (providers.data && !values.has(model)) setModel('__route__')
  }, [model, providers.data, values])
  useEffect(() => localStorage.setItem(MODEL_KEY, model), [model])

  // Auto-grow
  useEffect(() => {
    const el = areaRef.current
    if (!el) return
    el.style.height = 'auto'
    if (text) el.style.height = `${Math.min(el.scrollHeight, compact ? 112 : 240)}px`
  }, [text, compact])

  const { providerName, model: modelName } = parseChatModelOverride(model)
  const modelLabel = model === '__route__' ? '自动选择模型' : modelName

  const addFiles = (files: FileList | File[]) => {
    for (const file of Array.from(files)) {
      if (!file.type.startsWith('image/')) continue
      if (!IMAGE_TYPES.includes(file.type)) {
        toast.warning('仅支持 PNG、JPEG、GIF 或 WebP 图片', { description: file.name })
        continue
      }
      if (file.size > MAX_IMAGE_BYTES) {
        toast.warning('图片不能超过 5MB', { description: file.name })
        continue
      }
      const reader = new FileReader()
      reader.onload = () => {
        const base64 = String(reader.result).split(',')[1]
        if (base64) setImages(prev => [...prev, base64].slice(0, 6))
      }
      reader.readAsDataURL(file)
    }
  }

  const selectSkill = (id: string) => {
    setActiveSkillId(id)
    setText('')
    setActiveIndex(0)
    setPickerClosed(false)
    areaRef.current?.focus()
  }

  const submit = async () => {
    if (busy || pending.current) return
    if (pickerOpen) {
      selectSkill(matches[highlighted].id)
      return
    }
    const value = text.trim()
    if (!value && !activeSkillId) return
    const explicit = availableSkills.find(skill => value === skill.command || value.startsWith(skill.command + ' '))
    const skillId = explicit?.id || activeSkillId
    const cleaned = explicit ? value.slice(explicit.command.length).trim() : value
    const outgoing = cleaned || (skillId === 'roadmap' ? '我想规划一条学习路线，请先了解我的目标和基础。' : '请帮我开始规划。')
    const epoch = requestEpoch.current
    pending.current = true
    try {
      const ok = await onSubmit({ text: outgoing, images, providerName, model: modelName, webSearch: true, skillId: skillId ?? undefined })
      if (ok && epoch === requestEpoch.current) {
        if (explicit) setActiveSkillId(explicit.id)
        setText(current => current === text ? '' : current)
        setImages(current => current === images ? [] : current.filter(image => !images.includes(image)))
        appended.current.clear()
        lastAppend.current = null
      }
    } catch {
      toast.error('发送失败，请重试')
    } finally {
      if (epoch === requestEpoch.current) pending.current = false
    }
  }

  return (
    <div className={s.dock} data-compact={compact || undefined}>
      {pickerOpen && <div id={id + '-skills'} className={s.skillPicker} role="group" aria-label="选择聊天 Skill">
        {matches.map((skill, index) => <button
          type="button"
          key={skill.id}
          data-active={index === highlighted || undefined}
          aria-current={index === highlighted || undefined}
          onClick={() => selectSkill(skill.id)}
        >
          <strong>{skill.command} · {skill.name}</strong><small>{skill.description}</small>
        </button>)}
        <button type="button" onClick={() => openSettings('skills')} className={s.skillManage}>管理 / 创建我的 Skill</button>
      </div>}
      {activeSkillId && <div className={s.skillActive}>
        <span>已启用 {availableSkills.find(skill => skill.id === activeSkillId)?.command ?? ('/' + activeSkillId)} · 多轮对话保持此模式</span>
        {activeSkillId === 'roadmap' && text.trim() && onImportRoadmap &&
          <button type="button" onClick={() => onImportRoadmap(text)}>将输入导入路线画布</button>}
        <button type="button" onClick={() => setActiveSkillId(null)}>退出 Skill ×</button>
      </div>}
      <div
        className={s.composer}
        data-dragging={dragging || undefined}
        onDragOver={e => {
          if (Array.from(e.dataTransfer.items).some(i => i.type.startsWith('image/'))) {
            e.preventDefault()
            setDragging(true)
          }
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={e => {
          e.preventDefault()
          setDragging(false)
          addFiles(e.dataTransfer.files)
        }}
      >
        {(context || images.length > 0) && (
          <div className={s.ctxRow}>
            {context && (
              <span className={s.ctxChip}>
                <AtSign aria-hidden />
                <span>{compact ? '@' : ''}{context.label}</span>
                <button type="button" aria-label={context.removeLabel ?? '移除上下文'} onClick={context.onRemove}>
                  <X />
                </button>
              </span>
            )}
            {images.map((img, i) => (
              <span key={i} className={s.thumb}>
                <img src={`data:image/png;base64,${img}`} alt={`待发送图片 ${i + 1}`} />
                <button type="button" aria-label="移除图片" onClick={() => setImages(prev => prev.filter((_, j) => j !== i))}>
                  <X />
                </button>
              </span>
            ))}
          </div>
        )}
        <textarea
          ref={areaRef}
          id={compact ? id : 'mnemox-chat-input'}
          aria-controls={pickerOpen ? id + '-skills' : undefined}
          className={s.textarea}
          rows={1}
          value={text}
          aria-label="问教练"
          placeholder={placeholder ?? '问教练，或让它帮你记笔记、排计划…'}
          onChange={e => {
            setText(e.target.value)
            setActiveIndex(0)
            setPickerClosed(false)
          }}
          onPaste={e => {
            const files = Array.from(e.clipboardData.files).filter(f => f.type.startsWith('image/'))
            if (files.length) {
              e.preventDefault()
              addFiles(files)
            }
          }}
          onKeyDown={e => {
            if (e.nativeEvent.isComposing || e.keyCode === 229) {
              e.stopPropagation()
              return
            }
            const undo = lastAppend.current
            if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z' && undo?.after === text) {
              e.preventDefault()
              setText(undo.before)
              appended.current.delete(undo.source)
              lastAppend.current = null
              return
            }
            if (pickerOpen && ['ArrowDown', 'ArrowUp', 'Escape'].includes(e.key)) {
              e.preventDefault()
              if (e.key === 'Escape') setPickerClosed(true)
              else setActiveIndex((highlighted + (e.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length)
              return
            }
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void submit()
            }
          }}
        />
        <div className={s.bar}>
          <input
            ref={fileRef}
            type="file"
            accept={IMAGE_TYPES.join(',')}
            multiple
            hidden
            onChange={e => {
              if (e.target.files) addFiles(e.target.files)
              e.target.value = ''
            }}
          />
          <IconButton label="添加图片" size="sm" onClick={() => fileRef.current?.click()}>
            <ImagePlus />
          </IconButton>
          <span className={s.barSpacer} />
          <Popover
            align="end"
            side="top"
            width={260}
            trigger={
              <button type="button" className={s.pill} aria-label={`聊天模型：${modelLabel}`}>
                <Cpu aria-hidden />
                <span>{modelLabel}</span>
                <ChevronDown aria-hidden />
              </button>
            }
          >
            <div className={s.modelList} role="radiogroup" aria-label="聊天模型">
              <PopoverClose asChild>
                <button type="button" role="radio" aria-checked={model === '__route__'} className={s.modelItem} onClick={() => setModel('__route__')}>
                  自动选择（按场景路由）
                  {model === '__route__' && <Check aria-hidden />}
                </button>
              </PopoverClose>
              {groups.map(g => (
                <div key={g.name}>
                  <div className={s.modelGroup}>{g.label}</div>
                  {g.models.map(m => {
                    const v = `${g.name}::${m}`
                    return (
                      <PopoverClose asChild key={v}>
                        <button type="button" role="radio" aria-checked={model === v} className={s.modelItem} onClick={() => setModel(v)}>
                          {m}
                          {model === v && <Check aria-hidden />}
                        </button>
                      </PopoverClose>
                    )
                  })}
                </div>
              ))}
              {groups.length === 0 && (
                <p className={s.modelEmpty}>
                  还没有可用的模型。
                  <PopoverClose asChild>
                    <button type="button" className={s.modelItem} style={{ padding: 0, minHeight: 0, color: 'var(--mx-ink-text)' }} onClick={() => openSettings('ai')}>
                      去配置 AI 模型
                    </button>
                  </PopoverClose>
                </p>
              )}
            </div>
          </Popover>
          {streaming ? (
            <button type="button" className={s.send} data-stop onClick={onStop} aria-label="停止生成">
              <Square />
            </button>
          ) : (
            <button type="button" className={s.send} disabled={(!text.trim() && !activeSkillId) || busy} onClick={() => void submit()} aria-label="发送">
              <ArrowUp />
            </button>
          )}
        </div>
      </div>
      {!compact && <div className={s.foot}>回答会标注参考来源；记笔记、排计划这类写入，都会先生成草案等你确认。</div>}
    </div>
  )
})
