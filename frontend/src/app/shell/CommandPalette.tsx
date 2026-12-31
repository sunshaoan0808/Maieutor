import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import * as RDialog from '@radix-ui/react-dialog'
import { useNavigate } from 'react-router-dom'
import { useQueryClient, type InfiniteData } from '@tanstack/react-query'
import {
  ArrowUpDown,
  ArrowUpRight,
  CircleX,
  CornerDownLeft,
  MessageSquarePlus,
  MessageSquareText,
  Moon,
  PanelLeft,
  PanelRight,
  Plus,
  Search,
  Settings,
  Sun,
  Timer,
} from 'lucide-react'
import { Kbd } from '../../ui/controls'
import { tr, useLocaleStore } from '../../i18n'
import { useThemeStore } from '../../stores/themeStore'
import type { Conversation } from '../../services/conversationApi'
import { getConversationPath } from '../../services/conversationRoute'
import { EXTRA_DESTINATIONS, PAGE_DESTINATIONS } from '../nav'
import { qk } from '../queryClient'
import { useShell } from './shellStore'
import { modKey } from './shortcutKey'
import s from './command.module.css'

interface Cmd {
  id: string
  group: string
  label: string
  icon: ReactNode
  hint?: string
  keywords?: string
  run: (originEl?: HTMLElement | null) => void
}

function highlight(label: string, q: string) {
  if (!q) return label
  const i = label.toLowerCase().indexOf(q.toLowerCase())
  if (i < 0) return label
  return (
    <>
      {label.slice(0, i)}
      <mark>{label.slice(i, i + q.length)}</mark>
      {label.slice(i + q.length)}
    </>
  )
}

function extractRecentConversations(
  data: InfiniteData<Conversation[]> | Conversation[] | undefined,
): Conversation[] {
  if (!data) return []
  const items = Array.isArray(data) ? data : Array.isArray(data.pages) ? data.pages.flat() : []
  const seen = new Set<number>()
  const result: Conversation[] = []
  for (const c of items) {
    if (c.is_archived || seen.has(c.id)) continue
    seen.add(c.id)
    result.push(c)
    if (result.length >= 8) break
  }
  return result
}

export function CommandPalette() {
  const open = useShell(st => st.commandOpen)
  const setOpen = useShell(st => st.setCommandOpen)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const toggleTheme = useThemeStore(st => st.toggle)
  const dark = useThemeStore(st => st.resolvedTheme === 'dark')
  const locale = useLocaleStore(st => st.locale)
  const [q, setQ] = useState('')
  const [idx, setIdx] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement | null>(null)
  const composingRef = useRef(false)

  const { defaultCmds, allCmds } = useMemo(() => {
    const go = (path: string) => () => navigate(path)
    const shell = useShell.getState()
    const cachedRecent =
      qc.getQueryData<InfiniteData<Conversation[]> | Conversation[]>(qk.sidebarRecentConversations)
      ?? qc.getQueryData<Conversation[]>(qk.conversations())
    const allConvs: Cmd[] = extractRecentConversations(cachedRecent).map(c => ({
      id: `c-${c.id}`,
      group: tr('接着看'),
      label: c.title || tr('未命名对话'),
      icon: <MessageSquareText />,
      hint: c.updated_at?.slice(5, 10).replace('-', '/'),
      keywords: 'recent chats 最近对话 接着看',
      run: go(getConversationPath(c.id)),
    }))
    const quickActions: Cmd[] = [
      { id: 'a-ask', group: tr('快捷操作'), label: tr('新对话'), icon: <MessageSquarePlus />, keywords: '问教练一个问题 chat ask 对话 提问 actions 操作', run: go('/') },
      { id: 'a-note', group: tr('快捷操作'), label: tr('新建笔记'), icon: <Plus />, keywords: 'note 笔记 actions 操作', run: go('/notes?new=1') },
      { id: 'a-focus', group: tr('快捷操作'), label: tr('预设 25 分钟专注'), icon: <Timer />, keywords: '开始 25 分钟专注 pomodoro 番茄 focus actions 操作', run: go('/pomodoro?quick=25') },
    ]
    const pages: Cmd[] = [...PAGE_DESTINATIONS, ...EXTRA_DESTINATIONS].map(
      d => ({
        id: `p-${d.path}`,
        group: tr('全部页面与工具'),
        label: d.label,
        icon: d.icon,
        keywords: `${d.keywords ?? ''} go to 前往`,
        run: go(d.path),
      }),
    )
    const tools: Cmd[] = [
      { id: 'a-theme', group: tr('全部页面与工具'), label: dark ? tr('切换到浅色') : tr('切换到深色'), icon: dark ? <Sun /> : <Moon />, keywords: 'theme 主题 dark light actions 操作', run: originEl => toggleTheme(originEl) },
      { id: 'a-side', group: tr('全部页面与工具'), label: tr('展开 / 收起侧栏'), icon: <PanelLeft />, hint: `${modKey} \\`, keywords: 'sidebar actions 操作', run: shell.toggleSidebar },
      { id: 'a-aside', group: tr('全部页面与工具'), label: tr('打开 / 关闭上下文面板'), icon: <PanelRight />, hint: `${modKey} .`, keywords: 'evidence 证据 panel actions 操作', run: shell.toggleAside },
      { id: 'a-settings', group: tr('全部页面与工具'), label: tr('打开设置'), icon: <Settings />, hint: `${modKey} ,`, keywords: 'settings 设置 ai 模型 actions 操作', run: () => shell.openSettings('appearance') },
      { id: 'a-ai', group: tr('全部页面与工具'), label: tr('AI 模型与联网搜索'), icon: <Settings />, keywords: 'provider model 模型 api key 搜索 actions 操作', run: () => shell.openSettings('ai') },
      { id: 'a-prompts', group: tr('全部页面与工具'), label: tr('编辑提示词'), icon: <Settings />, keywords: 'prompt 提示词 模板 actions 操作', run: () => shell.openSettings('prompts') },
    ]
    return {
      defaultCmds: [...allConvs.slice(0, 8), ...quickActions, ...pages, ...tools],
      allCmds: [...allConvs, ...quickActions, ...pages, ...tools],
    }
  }, [navigate, qc, toggleTheme, dark, open, locale])

  const filtered = useMemo(() => {
    const text = q.trim()
    const k = text.toLowerCase()
    if (!k) return defaultCmds
    const matches = allCmds.filter(c => c.label.toLowerCase().includes(k) || c.group.toLowerCase().includes(k) || (c.keywords ?? '').toLowerCase().includes(k))
    // An exact page name (e.g. 笔记) should win over a related action (新建笔记).
    const exact = matches.find(c => c.label.toLowerCase() === k)
    if (exact) {
      const rank = (c: Cmd) => c === exact ? 0 : c.group === exact.group ? 1 : 2
      matches.sort((a, b) => rank(a) - rank(b))
    }
    matches.push({
      id: 'draft', group: matches.length ? tr('教练对话') : tr('没有匹配的页面、操作或对话'),
      label: tr('带到教练输入框'), icon: <MessageSquarePlus />,
      run: () => navigate(`/?ask=${encodeURIComponent(text)}`),
    })
    return matches
  }, [defaultCmds, allCmds, q, navigate])

  useEffect(() => {
    if (!open) {
      setQ('')
      setIdx(0)
      composingRef.current = false
    }
  }, [open])
  useEffect(() => {
    const list = listRef.current
    if (!list) return
    if (idx === 0) list.scrollTop = 0
    else list.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [idx, q])

  const run = (c?: Cmd, originEl?: HTMLElement | null) => {
    if (!c) return
    setOpen(false)
    useShell.getState().setMobileNav(false)
    // Let the dialog release focus before navigating / opening another layer.
    requestAnimationFrame(() => c.run(originEl))
  }

  let lastGroup = ''
  return (
    <RDialog.Root open={open} onOpenChange={setOpen}>
      <RDialog.Portal>
        <RDialog.Overlay className={s.overlay} />
        <RDialog.Content
          className={s.palette}
          aria-describedby={undefined}
          onEscapeKeyDown={e => { if (e.isComposing) e.preventDefault() }}
        >
          <RDialog.Title className="mx-visually-hidden">命令面板</RDialog.Title>
          <div className={s.inputRow}>
            <Search aria-hidden />
            <input
              autoFocus
              ref={inputRef}
              aria-label={tr('搜索或跳转')}
              className={s.input}
              placeholder="搜索页面、对话，或输入一个问题…"
              value={q}
              onChange={e => { setQ(e.target.value); setIdx(0) }}
              onCompositionStart={() => { composingRef.current = true }}
              onCompositionEnd={() => { composingRef.current = false }}
              onKeyDown={e => {
                if (e.nativeEvent.isComposing || composingRef.current || e.keyCode === 229) return
                if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                  e.preventDefault()
                  const delta = e.key === 'ArrowDown' ? 1 : -1
                  setIdx(i => (i + delta + filtered.length) % filtered.length)
                } else if (e.key === 'Enter') {
                  if (e.repeat) {
                    e.preventDefault()
                    return
                  }
                  e.preventDefault()
                  const activeEl = listRef.current?.querySelector<HTMLElement>('[data-active="true"]') ?? inputRef.current
                  run(filtered[idx], activeEl)
                }
              }}
              role="combobox"
              aria-expanded
              aria-controls="mx-command-list"
              aria-activedescendant={filtered[idx] ? `cmd-${filtered[idx].id}` : undefined}
            />
            {q && <button type="button" className={s.clear} aria-label={tr('清除搜索')} onClick={() => {
              setQ('')
              setIdx(0)
              inputRef.current?.focus()
            }}><CircleX size={16} aria-hidden /></button>}
            <RDialog.Close className={s.close} aria-label={tr('关闭')}>
              <Kbd>Esc</Kbd><span>{tr('取消')}</span>
            </RDialog.Close>
          </div>
          <div className={s.list} role="listbox" id="mx-command-list" ref={listRef}>
            {filtered.map((c, i) => {
              const header = c.group !== lastGroup ? (lastGroup = c.group) : null
              return (
                <div key={c.id}>
                  {header && <div className={s.group}>{header}</div>}
                  <button
                    id={`cmd-${c.id}`}
                    type="button"
                    tabIndex={-1}
                    role="option"
                    aria-selected={i === idx}
                    className={s.item}
                    data-active={i === idx || undefined}
                    onMouseMove={() => setIdx(i)}
                    onClick={e => run(c, e.currentTarget)}
                  >
                    {c.icon}
                    <span className={s.itemLabel}>{c.id === 'draft' ? c.label : highlight(c.label, q.trim())}</span>
                    {c.hint && <span className={s.hint}>{c.hint}</span>}
                    {c.id === 'draft' && <ArrowUpRight aria-hidden />}
                  </button>
                </div>
              )
            })}
          </div>
          <div className={s.foot}>
            <span>
              <ArrowUpDown aria-hidden />
              选择
            </span>
            <span>
              <CornerDownLeft aria-hidden />
              打开
            </span>
            <span className={s.shortcut}><Kbd>{modKey}</Kbd><Kbd>K</Kbd></span>
          </div>
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  )
}
