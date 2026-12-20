import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LandingPage } from './LandingPage'
import { useLocaleStore } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'

vi.mock('../../app/useSourceCodeUrl', () => ({
  useSourceCodeUrl: () => 'https://github.com/wlohf/Maieutor',
}))

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    unobserve() {}
    disconnect() {}
  })
  useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false })
  useLocaleStore.getState().setLocale('zh-CN')
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useLocaleStore.getState().setLocale('zh-CN')
  localStorage.removeItem('mx_locale')
  useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false })
  vi.unstubAllGlobals()
})

async function renderLanding() {
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={['/welcome']}>
        <LandingPage />
      </MemoryRouter>,
    )
  })
}

function findButton(text: string, exact = false): HTMLButtonElement {
  const btn = [...host.querySelectorAll('button')].find(b => {
    const content = (b.textContent ?? '').trim()
    return exact ? content === text : content.includes(text)
  })
  if (!btn) throw new Error(`Button "${text}" not found`)
  return btn
}

describe('LandingPage', () => {
  it('renders Chinese by default and switches cleanly to English', async () => {
    await renderLanding()
    expect(host.textContent).toContain('不替你学，教会学。'.replace('教会学', '教你会学'))
    expect(host.textContent).toContain('为什么不是又一个 AI 聊天框')
    expect(host.textContent).toContain('登录 / 开始')

    const localeToggle = host.querySelector<HTMLButtonElement>('button[aria-label="切换到英文"]')!
    await act(async () => localeToggle.click())

    expect(host.textContent).toContain('Learn how to learn')
    expect(host.textContent).toContain('Not passive Q&A—a proactive study coach Agent')
    expect(host.textContent).toContain('Why not another AI chat box')
    expect(host.textContent).toContain('Cognitive science built into the system')
    expect(host.textContent).toContain('Open-source, self-hosted—full control over your data & models')
  })

  it('renders proactive study coach Agent orbital radar and allows satellite selection', async () => {
    await renderLanding()
    expect(host.textContent).toContain('不只是被动问答，一位会主动思考的学习教练 Agent')
    expect(host.textContent).toContain('后台主动巡检 · 四档克制决策')

    await act(async () => findButton('静默备课').click())
    expect(host.textContent).toContain('静默备课 · 零打扰预热')
  })

  it('supports interactive pedagogy lab (Feynman, FSRS, Pomodoro) and RAG/Nebula sections', async () => {
    await renderLanding()
    expect(host.textContent).toContain('私有 RAG 知识库，句句都能跳回原书那一页')
    expect(host.textContent).toContain('把零散概念织成网')

    // Switch to Feynman strategy and toggle critique -> passed
    await act(async () => findButton('费曼学习法检验').click())
    expect(host.textContent).toContain('黑盒词揪出')
    await act(async () => findButton('查看补齐漏洞后').click())
    expect(host.textContent).toContain('费曼检验通过')

    // Switch to FSRS strategy
    await act(async () => findButton('FSRS 间隔练习与记忆卡').click())
    expect(host.textContent).toContain('90% TARGET')

    // Switch to Pomodoro dial and stamp seal
    await act(async () => findButton('番茄钟专注与节律画像').click())
    expect(host.textContent).toContain('墨砚日晷')
    await act(async () => findButton('模拟落印 +1').click())
    expect(host.textContent).toContain('今日专注印记')
  })

  it('supports interactive 4-act study loop showcase controls', async () => {
    await renderLanding()

    // Act 1: toggle side-thread concept drawer
    expect(host.textContent).toContain('划词术语：点积方差随维度增长')
    await act(async () => findButton('方差会怎么变化').click())
    expect(host.textContent).toContain('小窗已收起')

    // Act 2: switch PDF citation to [P.7]
    await act(async () => findButton('原文证据定位').click())
    expect(host.textContent).toContain('Page 4 / 15')
    await act(async () => findButton('[P.7]').click())
    expect(host.textContent).toContain('Page 7 / 15')
    expect(host.textContent).toContain('Multi-Head Attention')

    // Act 3: approve draft before write
    await act(async () => findButton('草稿确认写入').click())
    expect(host.textContent).toContain('待你确认')
    await act(async () => findButton('确认写入', true).click())
    expect(host.textContent).toContain('已确认写入')

    // Act 4: reveal FSRS recall answer and grade mastery
    await act(async () => findButton('今日行动与复习').click())
    await act(async () => findButton('我已试着复述，核对要点').click())
    await act(async () => findButton('清楚掌握 · 11 天').click())
    expect(host.textContent).toContain('已排期：11 天后复测')
  })

  it('switches distillation showcase tabs, previews SKILL.md export, and translates cleanly to English', async () => {
    await renderLanding()
    const section = host.querySelector('#distillation')!
    expect(section.textContent).toContain('整书认知骨架')
    await act(async () => findButton('预览 SKILL.md 导出').click())
    expect(section.textContent).toContain('概念先修链')

    await act(async () => findButton('我的学习 DNA').click())
    expect(section.textContent).toContain('6.4')
    expect(section.textContent).toContain('9.3')

    await act(async () => findButton('中 / EN').click())
    expect(section.textContent).toContain('Learner DNA')
    expect(section.textContent).not.toMatch(/[\u3400-\u9fff]/)
    await act(async () => findButton('Book & folder cognitive skeleton').click())
    expect(section.textContent).not.toMatch(/[\u3400-\u9fff]/)
  })

  it('switches deployment tabs and adapts CTA when authenticated', async () => {
    useAuthStore.setState({
      isAuthenticated: true,
      isLoading: false,
      user: { id: 1, username: 'learner', email: 'a@b.c', is_active: true, created_at: '2026-01-01' },
    })
    await renderLanding()
    expect(host.textContent).toContain('进入学习舱')
    expect(host.textContent).toContain('docker-compose.prebuilt.yml')

    await act(async () => findButton('本地源码构建').click())
    expect(host.textContent).toContain('up -d --build')
  })
})
