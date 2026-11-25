import type { ReactNode } from 'react'
import {
  BookOpenCheck,
  Brain,
  CalendarRange,
  ChartNoAxesColumn,
  CircleX,
  Compass,
  FileText,
  Grid3x3,
  Layers,
  Library,
  Lightbulb,
  MessageSquareText,
  Route,
  NotebookPen,
  Sunrise,
  Target,
  Timer,
  Waypoints,
} from 'lucide-react'

/*
 * Navigation model: primary shortcuts for daily work plus topic hubs.
 *   今天 · 教练对话 · 番茄钟               — direct everyday actions
 *   复习  到期复习 · 错题本 · 记忆卡
 *   资料  资料库 · 笔记
 *   计划  学习计划 · 目标
 *   洞察  学习报告 · 掌握度 · 知识图谱 · 长期记忆   (shown once there is something to look at)
 * Each hub is a set of tabs over the existing pages, so every route the
 * backend deep-links to (/review, /goals, /pomodoro …) keeps working as is.
 */

export type BadgeKey = 'reviewDue' | 'memoryPending'

export interface HubTab {
  path: string
  label: string
  icon: ReactNode
  /** extra path prefixes that belong to this tab */
  match?: string[]
  keywords?: string
}

export interface NavEntry {
  key: string
  path: string
  label: string
  icon: ReactNode
  /** extra path prefixes that should mark this entry active */
  match?: string[]
  badgeKey?: BadgeKey
  /** pages grouped under this entry, shown as tabs in the top bar */
  tabs?: HubTab[]
  /** hidden from the sidebar until the learner has something to look at */
  needsData?: boolean
}

export const PRIMARY_NAV: NavEntry[] = [
  { key: 'today', path: '/today', label: '今天', icon: <Sunrise />, match: ['/dashboard', '/agent', '/intervention'] },
  { key: 'roadmap', path: '/roadmap', label: '学习路线', icon: <Route /> },
  { key: 'coach', path: '/', label: '教练对话', icon: <MessageSquareText />, match: ['/conversations'] },
  { key: 'focus', path: '/pomodoro', label: '番茄钟', icon: <Timer /> },
]

export const HUB_NAV: NavEntry[] = [
  {
    key: 'review', path: '/review', label: '复习', icon: <BookOpenCheck />, badgeKey: 'reviewDue',
    tabs: [
      { path: '/review', label: '到期复习', icon: <BookOpenCheck />, keywords: 'review 复习 回忆' },
      { path: '/wrong-questions', label: '错题本', icon: <CircleX />, keywords: 'wrong 错题' },
      { path: '/anki', label: '记忆卡', icon: <Layers />, keywords: 'anki card 卡片' },
    ],
  },
  {
    key: 'library', path: '/materials', label: '资料', icon: <Library />,
    tabs: [
      { path: '/materials', label: '资料库', icon: <Library />, keywords: 'material pdf 资料 上传' },
      { path: '/notes', label: '笔记', icon: <FileText />, keywords: 'note 笔记 obsidian' },
    ],
  },
  {
    key: 'plan', path: '/plans', label: '计划', icon: <CalendarRange />,
    tabs: [
      { path: '/plans', label: '学习计划', icon: <CalendarRange />, keywords: 'plan 计划 日程' },
      { path: '/goals', label: '目标', icon: <Target />, keywords: 'goal 目标 任务' },
    ],
  },
  {
    key: 'insight', path: '/eda', label: '洞察', icon: <Lightbulb />, badgeKey: 'memoryPending', needsData: true,
    tabs: [
      { path: '/eda', label: '学习报告', icon: <ChartNoAxesColumn />, match: ['/profile'], keywords: 'report 报告 画像' },
      { path: '/mastery', label: '掌握度', icon: <Grid3x3 />, match: ['/progress', '/knowledge-lab'], keywords: 'mastery 掌握' },
      { path: '/graph', label: '知识图谱', icon: <Waypoints />, keywords: 'graph 图谱 关系' },
      { path: '/memory', label: '长期记忆', icon: <Brain />, keywords: 'memory 记忆 确认' },
    ],
  },
]

/** The sidebar shows these, in order. */
export const ALL_NAV: NavEntry[] = [...PRIMARY_NAV, ...HUB_NAV]

/** Every page the command palette can jump to: the primary entries plus each hub's tabs. */
export const PAGE_DESTINATIONS: Array<{ path: string; label: string; icon: ReactNode; keywords?: string }> = [
  ...PRIMARY_NAV.map(({ path, label, icon }) => ({ path, label, icon })),
  ...HUB_NAV.flatMap(hub => (hub.tabs ?? []).map(({ path, label, icon, keywords }) => ({ path, label, icon, keywords }))),
]

/** Secondary destinations reachable from pages and the command palette. */
export const EXTRA_DESTINATIONS: Array<{ path: string; label: string; icon: ReactNode; keywords?: string }> = [
  { path: '/agent', label: '教练工作台', icon: <Compass />, keywords: 'agent 自主 建议 kernel' },
  { path: '/eda#profile', label: '学习画像', icon: <ChartNoAxesColumn />, keywords: 'profile 画像 能力 薄弱' },
  { path: '/eda?tab=intervention', label: '今天的状态检查', icon: <ChartNoAxesColumn />, keywords: 'intervention 干预 提醒 风险' },
  { path: '/progress', label: '进度引擎', icon: <Grid3x3 />, keywords: 'progress 进度' },
  { path: '/knowledge-lab', label: 'Knowledge Lab', icon: <NotebookPen />, keywords: 'claim 知识 图谱 lab' },
]

function matches(pathname: string, prefix: string): boolean {
  if (prefix === '/') return pathname === '/'
  return pathname === prefix || pathname.startsWith(`${prefix}/`) || pathname.startsWith(`${prefix}?`)
}

export function isTabActive(pathname: string, tab: HubTab): boolean {
  return matches(pathname, tab.path) || (tab.match ?? []).some(p => matches(pathname, p))
}

export function isEntryActive(pathname: string, entry: NavEntry): boolean {
  if (matches(pathname, entry.path)) return true
  if ((entry.match ?? []).some(p => matches(pathname, p))) return true
  return (entry.tabs ?? []).some(tab => isTabActive(pathname, tab))
}

export function findActiveEntry(pathname: string): NavEntry | undefined {
  return ALL_NAV.find(e => isEntryActive(pathname, e))
}

export function findActiveTab(pathname: string, entry: NavEntry | undefined): HubTab | undefined {
  return entry?.tabs?.find(tab => isTabActive(pathname, tab))
}
