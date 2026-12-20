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
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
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
  window.localStorage?.removeItem('mx_locale')
  useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false })
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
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

async function clickButton(text: string) {
  await act(async () => findButton(text, true).click())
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
  it('shows the workspace and coach evidence without any setup, including in English', async () => {
    await renderLanding()
    expect(host.querySelector('h1')?.textContent).toContain('自己做，第一步呢？')
    const roles = host.querySelector('#study-roles')!
    expect(roles.textContent).toContain('身兼四职')
    expect(host.textContent).toContain('登录 / 开始')
    expect(host.querySelector('#workspace img')?.getAttribute('alt')).toContain('分栏笔记')
    const highlights = host.querySelector('#compare')!
    expect(highlights.querySelectorAll('img')).toHaveLength(4)
    expect(highlights.querySelector('details')).toBeNull()
    expect(highlights.textContent).toContain('误判')
    expect(highlights.textContent).toContain('换道题再试试')
    expect(highlights.querySelector('img[alt*="延迟复测"]')).not.toBeNull()

    const localeToggle = host.querySelector<HTMLButtonElement>('button[aria-label="切换到英文"]')!
    await act(async () => localeToggle.click())

    expect(host.querySelector('h1')?.textContent).toContain('step one')
    expect(roles.textContent).toContain('page 42')
    expect(roles.textContent).not.toMatch(/[\u3400-\u9fff]/)
    expect(host.querySelector('#workspace img')?.getAttribute('alt')).toContain('notes')
    expect(highlights.textContent).toContain('a new problem')
    expect(highlights.querySelector('img[alt*="retest"]')).not.toBeNull()
    expect(highlights.textContent).not.toMatch(/[\u3400-\u9fff]/)
  })

  it('opens the full workspace image and returns to the inline preview', async () => {
    await renderLanding()
    const image = host.querySelector<HTMLImageElement>('#workspace img')!
    await act(async () => image.click())
    const dialog = document.querySelector('[role="dialog"]')!
    expect(dialog.querySelector('img')?.src).toBe(image.src)
    await act(async () => dialog.querySelector<HTMLButtonElement>('button[aria-label="关闭"]')!.click())
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(host.querySelector('#workspace img')).toBe(image)
  })

  it('exposes both lesson decisions and all demos on the first read, before the supporting tools', async () => {
    await renderLanding()
    const order = [...host.querySelectorAll('main > section[id]')].map(el => el.id)
    expect(order).toEqual(expect.arrayContaining(['coach-agent', 'explore', 'rag', 'showcase', 'strategies', 'practice', 'systems', 'deploy']))
    expect(order.indexOf('coach-agent')).toBeLessThan(order.indexOf('systems'))
    expect(order.indexOf('practice')).toBeLessThan(order.indexOf('systems'))
    expect(host.querySelector('main details')).toBeNull()
    const lesson = host.querySelector('#next-lesson')!
    expect(lesson.textContent).toContain('因为正方体有六个面')
    expect(lesson.textContent).toContain('因为这一刀切到了六个面')
    expect(host.querySelector('#practice img[alt*="答错"]')).not.toBeNull()
    expect(host.querySelector('#practice img[alt*="答对"]')).not.toBeNull()
    expect(host.querySelector('#systems')?.textContent).toContain('墨砚日晷')
  })

  it('keeps the route and the matching question available when changing language and opening the full map', async () => {
    await renderLanding()
    const route = host.querySelector('#roadmap')!
    const progress = route.querySelector('progress')!
    expect([progress.value, progress.max]).toEqual([4, 8])
    expect(route.querySelector('[aria-current="step"]')?.textContent).toContain('判断截面形状')
    const question = host.querySelector(route.querySelector('a')!.hash)!
    expect(question.querySelector('img')?.alt).toContain('四长两短')
    const zhImages = [route, question].map(section => section.querySelector('img')!.src)
    await clickButton('中 / EN')
    for (const [i, section] of [route, question].entries()) {
      expect(section.querySelector('img')!.src).not.toBe(zhImages[i])
      expect(section.textContent).not.toMatch(/[\u3400-\u9fff]/)
    }
    expect(route.querySelector('[aria-current="step"]')?.textContent).toContain('Cross sections')
    const map = route.querySelector('img')!
    await act(async () => map.click())
    expect(document.querySelector<HTMLImageElement>('[role="dialog"] img')?.src).toBe(map.src)
  })

  it('stretches only the four sloping sides as the learner adjusts the height', async () => {
    await renderLanding()
    const figure = host.querySelector('#questions figure')!
    const slider = figure.querySelector('input')!
    // Measure the face-on drawing independently of the numeric readout.
    const lengths = () => {
      const points = [...figure.querySelectorAll('circle')].slice(-6).map(point =>
        [Number(point.getAttribute('cx')), Number(point.getAttribute('cy'))])
      return points.map(([x, y], i) => {
        const [nextX, nextY] = points[(i + 1) % points.length]
        return Math.hypot(nextX - x, nextY - y)
      }).sort((a, b) => a - b)
    }
    const adjust = async (height: string) => act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(slider, height)
      slider.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(slider.value).toBe('2')
    expect(slider.getAttribute('aria-valuetext')).toContain('四长两短')
    const doubled = lengths()
    await adjust('1')
    const original = lengths()
    expect(original[0]).toBeCloseTo(original[5])
    expect(slider.getAttribute('aria-valuetext')).toContain('六条等长')
    await adjust('1.5')
    const partial = lengths()
    for (const i of [0, 1, 2, 3, 4, 5]) {
      expect(partial[i] / original[i]).toBeCloseTo(i < 2 ? 1 : 1.27)
      expect(doubled[i] / original[i]).toBeCloseTo(i < 2 ? 1 : 1.58)
    }
    expect(slider.getAttribute('aria-valuetext')).toContain('1.27')
  })

  it('keeps a quoted step when the learner moves on, and clears it for another example', async () => {
    await renderLanding()
    const demo = host.querySelector('#explore')!
    expect(demo.querySelector('[data-scene=profit-simulator]')).not.toBeNull()
    await clickButton('引用这一步')
    const profitQuote = demo.querySelector('blockquote')!.textContent
    expect(profitQuote).toContain('40.0%')

    const revenueSlider = demo.querySelector<HTMLInputElement>('input[aria-label="营业收入（元）"]')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(revenueSlider, '20000')
      revenueSlider.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(demo.textContent).toContain('70.0%')
    expect(demo.querySelector('blockquote')?.textContent).toBe(profitQuote)

    await act(async () => findButton('咖啡快了两分钟').click())
    expect(demo.querySelector('blockquote')).toBeNull()
    await clickButton('引用这一步')
    const quote = demo.querySelector('blockquote')!.textContent
    expect(quote).toContain('3 分钟')
    const slider = demo.querySelector('input[type=range]')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(slider, '6')
      slider.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(demo.textContent).toContain('6 分钟')
    expect(demo.querySelector('blockquote')?.textContent).toBe(quote)
    await act(async () => findButton('两点重合了').click())
    expect(demo.querySelector('blockquote')).toBeNull()
    expect(demo.querySelector('[data-scene=curve]')).not.toBeNull()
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

    await clickButton('中 / EN')
    expect(section.textContent).toContain('Learner DNA')
    expect(section.textContent).not.toMatch(/[\u3400-\u9fff]/)
    await act(async () => findButton('Book & folder cognitive skeleton').click())
    expect(section.textContent).not.toMatch(/[\u3400-\u9fff]/)
  })

  it('switches the next step and withdraws the worked answer when the learner wants to try', async () => {
    await renderLanding()
    const story = host.querySelector('#compare')!
    await clickButton('还是没看懂')
    expect(story.querySelector('[aria-current=step]')?.textContent).toBe('分清两条线')
    expect(story.textContent).toContain('换成考试想想')
    await clickButton('我想自己试')
    expect(story.querySelector('[aria-current=step]')?.textContent).toBe('换个场景独立选')
    expect(story.textContent).not.toContain('换成考试想想')
    expect(story.textContent).toContain('拿什么数据')
  })

  it('renders the coach orbit and allows satellite selection', async () => {
    await renderLanding()
    expect(host.textContent).toContain('你在专注，先不打扰')
    await clickButton('提醒我')
    expect(host.textContent).toContain('合上书再讲一遍')
  })

  it('supports interactive pedagogy lab (Feynman, FSRS, Pomodoro) and RAG/Nebula sections', async () => {
    await renderLanding()
    expect(host.textContent).toContain('优先处理 · 3.2')
    await act(async () => findButton('点引用回到书里').click())
    expect(host.textContent).toContain('查看原文 · 第 4 页')
    expect(host.querySelector('#systems svg[role=group]')).not.toBeNull()

    // Switch to Feynman strategy and toggle critique -> passed
    expect(host.textContent).toContain('考试也一定更好')
    await act(async () => findButton('查看补齐漏洞后').click())
    expect(host.textContent).toContain('要看没练过的题')

    // Switch to FSRS strategy
    await clickButton('记忆卡')
    expect(host.textContent).toContain('90% TARGET')

    // Switch to Pomodoro dial and stamp seal
    expect(host.textContent).toContain('墨砚日晷')
    await act(async () => findButton('模拟落印 +1').click())
    expect(host.textContent).toContain('今日专注印记')
  })

  it('supports interactive 4-act study loop showcase controls', async () => {
    await renderLanding()

    // Act 1: toggle side-thread concept drawer
    expect(host.textContent).toContain('「方差」是什么？')
    await act(async () => findButton('方差会怎么变化').click())
    expect(host.textContent).toContain('小窗已收起')

    // Act 2: switch PDF citation to [P.7]
    await act(async () => findButton('对照原文').click())
    expect(host.textContent).toContain('Page 4 / 15')
    await act(async () => findButton('[P.7]').click())
    expect(host.textContent).toContain('Page 7 / 15')
    expect(host.textContent).toContain('Multi-Head Attention')

    // Act 3: approve draft before write
    await act(async () => findButton('留下笔记').click())
    expect(host.textContent).toContain('待你确认')
    await act(async () => findButton('确认写入', true).click())
    expect(host.textContent).toContain('已确认写入')

    // Act 4: self-rating changes the example interval, not an independent retest result.
    await act(async () => findButton('过几天再练').click())
    await act(async () => findButton('我已试着复述，核对要点').click())
    await clickButton('记得很清楚 · 11 天')
    expect(host.textContent).toContain('示例：11 天后复习')
    await clickButton('中 / EN')
    expect(host.textContent).toContain('Example: review in 11 days')
  })

  it('switches deployment tabs and adapts CTA when authenticated', async () => {
    useAuthStore.setState({
      isAuthenticated: true,
      isLoading: false,
      user: { id: 1, username: 'learner', email: 'a@b.c', is_active: true, created_at: '2026-01-01' },
    })
    await renderLanding()
    expect(host.textContent).toContain('进入学习舱')
    expect(host.querySelector('main a')?.getAttribute('href')).toBe('/today')
    expect(host.textContent).not.toContain('docker-compose.prebuilt.yml')
    await clickButton('查看部署命令')
    const dialog = document.querySelector('[role="dialog"]')!
    expect(dialog.textContent).toContain('up -d --build')
    expect(dialog.textContent).toContain('python3 scripts/init_local_env.py')

    await act(async () => dialog.querySelectorAll<HTMLButtonElement>('[role="tab"]')[1].click())
    expect(dialog.textContent).toContain('docker-compose.prebuilt.yml')

    const psBtn = Array.from(dialog.querySelectorAll<HTMLButtonElement>('button')).find(b => b.textContent?.includes('Windows PowerShell'))!
    await act(async () => psBtn.click())
    expect(dialog.textContent).toContain("$ErrorActionPreference = 'Stop'")
    expect(dialog.textContent).not.toContain('&&')
  })
})
