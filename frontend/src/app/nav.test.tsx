import { expect, it } from 'vitest'
import { ALL_NAV, EXTRA_DESTINATIONS, MORE_NAV, PAGE_DESTINATIONS, findActiveEntry, findActiveTab } from './nav'

it('exposes the four daily tabs followed by the more group (roadmap/plan folded into courses)', () => {
  expect(ALL_NAV.map(entry => entry.label)).toEqual(['今天', '课程', '资料', '复习', '教练对话', '世界', '番茄钟', '洞察'])
  expect(findActiveEntry('/courses')?.key).toBe('courses')
  expect(findActiveEntry('/pomodoro')?.key).toBe('focus')
  expect(findActiveEntry('/roadmap')?.key).toBe('courses')
  expect(findActiveEntry('/plans')?.key).toBe('courses')
  expect(findActiveEntry('/goals')?.key).toBe('courses')
  expect(MORE_NAV.some(entry => entry.key === 'roadmap' || entry.key === 'plan')).toBe(false)
})

it.each([
  ['/review', '复习', '到期复习'],
  ['/wrong-questions', '复习', '错题本'],
  ['/anki', '复习', '记忆卡'],
  ['/materials', '资料', '资料库'],
  ['/materials/12', '资料', '资料库'],
  ['/notes', '资料', '笔记'],
  ['/eda', '洞察', '学习报告'],
  ['/profile', '洞察', '学习报告'],
  ['/mastery', '洞察', '知识星图'],
  ['/graph', '洞察', '知识星图'],
  ['/dna', '洞察', '学习 DNA'],
  ['/memory', '洞察', '长期记忆'],
])('keeps the old address %s working as %s › %s', (path, hub, tab) => {
  const entry = findActiveEntry(path)
  expect(entry?.label).toBe(hub)
  expect(findActiveTab(path, entry)?.label).toBe(tab)
})

it.each([['/today', '今天'], ['/courses', '课程'], ['/agent', '今天'], ['/coach', '教练对话'], ['/conversations/5', '教练对话'], ['/pomodoro', '番茄钟'], ['/roadmap', '课程'], ['/progress', '课程'], ['/goals', '课程'], ['/plans', '课程']])(
  'maps %s to %s without tabs', (path, label) => {
    const entry = findActiveEntry(path)
    expect(entry?.label).toBe(label)
    expect(findActiveTab(path, entry)).toBeUndefined()
  })

it('keeps every page reachable from the command palette', () => {
  const paths = PAGE_DESTINATIONS.map(d => d.path)
  for (const path of ['/today', '/courses', '/coach', '/review', '/wrong-questions', '/anki', '/materials', '/notes',
    '/pomodoro', '/eda', '/graph', '/dna', '/memory']) {
    expect(paths).toContain(path)
  }
  // 路线 / 计划 / 目标不再作为顶层页面出现在命令面板，而是课程详情内的 tabs
  for (const path of ['/roadmap', '/plans', '/goals']) {
    expect(paths).not.toContain(path)
  }
  expect(new Set(paths).size).toBe(paths.length)
})

it('shows insight in the more group and omits redundant /progress from EXTRA_DESTINATIONS', () => {
  const insight = MORE_NAV.find(entry => entry.key === 'insight')
  expect(insight?.needsData).toBeFalsy()
  expect(EXTRA_DESTINATIONS.some(d => d.path === '/progress')).toBe(false)
  expect(EXTRA_DESTINATIONS.some(d => d.path === '/agent')).toBe(false)
  expect(EXTRA_DESTINATIONS.some(d => d.path === '/knowledge-lab')).toBe(false)
  expect(PAGE_DESTINATIONS.some(d => d.path === '/agent' || d.path === '/knowledge-lab')).toBe(false)
})
