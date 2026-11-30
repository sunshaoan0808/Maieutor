import { useEffect, useState } from 'react'
import {
  Brain,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  GitBranch,
  HelpCircle,
  MessageSquareQuote,
  RefreshCw,
  Timer,
} from 'lucide-react'
import { Button } from '../../ui'
import { tr, useLocaleStore } from '../../i18n'
import { handleSpotlightMove } from './useSpotlight'
import s from './landing.module.css'

export type StrategyId = 'socratic' | 'feynman' | 'recall' | 'fsrs' | 'pomodoro' | 'visual'

interface StrategyMeta {
  id: StrategyId
  tag: string
  title: string
  subtitle: string
  howItWorks: string
  systemIntegration: string
}

export function StrategyLab() {
  useLocaleStore(st => st.locale)

  const [activeIdx, setActiveIdx] = useState(0)
  const [feynmanFixed, setFeynmanFixed] = useState(false)
  const [recallStep, setRecallStep] = useState<0 | 1 | 2>(1)
  const [pomodoroSec, setPomodoroSec] = useState(14 * 60 + 28)
  const [pomodoroRunning, setPomodoroRunning] = useState(true)
  const [seals, setSeals] = useState(2)

  const strategies: StrategyMeta[] = [
    {
      id: 'socratic',
      tag: '/socratic',
      title: tr('苏格拉底追问'),
      subtitle: tr('不直接甩答案，一步步引出自主推导'),
      howItWorks: tr('系统硬约束首轮不吐完整标准答案，先确认你的理解起点，每次只抛 1 个最小脚手架问题或反例；卡住超过两轮才给局部提示，留出关键一步由你完成。'),
      systemIntegration: tr('融入位置：对话页 /socratic 技能 + 划词临时追问小窗（拆分生僻术语而不打断主线）+ 自动提炼薄弱概念线索。'),
    },
    {
      id: 'feynman',
      tag: '/feynman',
      title: tr('费曼学习法检验'),
      subtitle: tr('用大白话讲给外行听，专门揪出伪理解'),
      howItWorks: tr('要求你用 3–5 句话、不堆砌黑盒术语把原理讲清楚。教练会先肯定准确部分，再精准标出「术语糊弄」「逻辑跳步」或「因果倒置」的位置，等你补齐漏洞再对照修正。'),
      systemIntegration: tr('融入位置：/feynman 技能 + 节点独立验收；只有无提示完整讲清，才计入真实掌握证据。'),
    },
    {
      id: 'recall',
      tag: tr('主动回忆'),
      title: tr('主动回忆与延迟独立复测'),
      subtitle: tr('合上书能讲出来，才算真正学会'),
      howItWorks: tr('克服“看懂了就是会了”的流畅性错觉。系统在复习与验收时默认先遮罩要点，要求你闭卷作答，并在隔天后触发延迟独立复测，用真实表现更新五维证据环。'),
      systemIntegration: tr('融入位置：「今日」优先任务 + 复习页主动回忆流 + 学习路线节点通关验收。'),
    },
    {
      id: 'fsrs',
      tag: 'FSRS · Anki',
      title: tr('FSRS 间隔练习与记忆卡'),
      subtitle: tr('在即将遗忘的临界点精准安排复习'),
      howItWorks: tr('内置现代 FSRS 间隔重复算法，根据每张卡片的回忆难度与稳定性动态推算下一次复习间隔，用更少的复习次数换取更高的长期留存率。'),
      systemIntegration: tr('融入位置：对话盲点、划词小窗、错题本均可一键起草记忆卡，经你确认后进入「记忆卡」与「到期复习」队列。'),
    },
    {
      id: 'pomodoro',
      tag: tr('专注舱'),
      title: tr('番茄钟专注与节律画像'),
      subtitle: tr('把专注绑定到具体章节，沉淀个人高效时段'),
      howItWorks: tr('提供「墨砚日晷」与「液态沙漏」双计时器。每完成一轮专注即落下一枚专注印记；系统长期观察你的顺手块长（短冲 / 25 分钟 / 深度块）与高效时段，反哺排程建议。'),
      systemIntegration: tr('融入位置：路线图与资料页支持「带这一章去专注」，专注记录自动进入学习报告与今日进度。'),
    },
    {
      id: 'visual',
      tag: '/mindmap · /diagram',
      title: tr('思维导图与原理图解'),
      subtitle: tr('复杂机制一图看透，看懂后再留 1 题检验'),
      howItWorks: tr('对话内原生渲染 Mermaid 思维导图、流程图、时序图与沙箱 SVG/HTML 结构卡片，配合分步文字拆解与常见误解提示，文末自动附 1 道合图复述题。'),
      systemIntegration: tr('融入位置：/mindmap、/diagram、/compare、/deepread 等 10 个内置学习 Skill，支持本地 .md / .json 拖拽扩展。'),
    },
  ]

  const total = strategies.length
  const current = strategies[activeIdx]
  const prevIdx = (activeIdx - 1 + total) % total
  const nextIdx = (activeIdx + 1) % total
  const prevItem = strategies[prevIdx]
  const nextItem = strategies[nextIdx]

  useEffect(() => {
    if (current.id !== 'pomodoro' || !pomodoroRunning) return
    if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      return
    }
    const timer = window.setInterval(() => {
      setPomodoroSec(prev => (prev <= 1 ? 25 * 60 : prev - 1))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [current.id, pomodoroRunning])

  const iconFor = (id: StrategyId) => {
    switch (id) {
      case 'socratic': return <HelpCircle size={15} aria-hidden />
      case 'feynman': return <MessageSquareQuote size={15} aria-hidden />
      case 'recall': return <Brain size={15} aria-hidden />
      case 'fsrs': return <RefreshCw size={15} aria-hidden />
      case 'pomodoro': return <Timer size={15} aria-hidden />
      case 'visual': return <GitBranch size={15} aria-hidden />
    }
  }

  const mm = String(Math.floor(pomodoroSec / 60)).padStart(2, '0')
  const ss = String(pomodoroSec % 60).padStart(2, '0')
  const dialProgress = 1 - pomodoroSec / (25 * 60)
  const dialCircumference = 2 * Math.PI * 52

  return (
    <div className={s.carouselWrap}>
      {/* Selector pills + left/right wheel controls */}
      <div className={s.carouselControls}>
        <div className={s.carouselPills} role="tablist" aria-label={tr('学习策略与系统设计')}>
          {strategies.map((item, idx) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={activeIdx === idx}
              className={s.carouselPill}
              onClick={() => setActiveIdx(idx)}
            >
              {iconFor(item.id)}
              <span>{item.title}</span>
            </button>
          ))}
        </div>
        <div className={s.carouselArrows}>
          <button
            type="button"
            className={s.carouselArrowBtn}
            aria-label={tr('上一项学习策略')}
            onClick={() => setActiveIdx(prevIdx)}
          >
            <ChevronLeft size={16} aria-hidden />
          </button>
          <span className={s.carouselCounter}>
            {String(activeIdx + 1).padStart(2, '0')} / {String(total).padStart(2, '0')}
          </span>
          <button
            type="button"
            className={s.carouselArrowBtn}
            aria-label={tr('下一项学习策略')}
            onClick={() => setActiveIdx(nextIdx)}
          >
            <ChevronRight size={16} aria-hidden />
          </button>
        </div>
      </div>

      {/* 3D Perspective Coverflow Stage */}
      <div className={s.deckStage}>
        {/* Left angled 3D wing card */}
        <button
          type="button"
          className={`${s.deckWing} ${s.deckWingLeft}`}
          onClick={() => setActiveIdx(prevIdx)}
          aria-label={prevItem.title}
        >
          <span className={s.deckWingTag}>{prevItem.tag}</span>
          <span className={s.deckWingTitle}>{prevItem.title}</span>
          <span className={s.deckWingSub}>{prevItem.subtitle}</span>
        </button>

        {/* Center active 3D focal card */}
        <div
          key={current.id}
          className={`${s.deckCenter} ${s.spotCard}`}
          onPointerMove={handleSpotlightMove}
        >
          <div className={s.deckCenterGrid}>
            <div className={s.strategyCopy}>
              <span className={s.strategyBadge}>{current.tag}</span>
              <h3 className={s.strategyHeading}>{current.title}</h3>
              <p className={s.strategyParagraph}>{current.howItWorks}</p>
              <div className={s.strategyIntegration}>
                <span>{current.systemIntegration}</span>
              </div>
            </div>

            <div className={s.strategyVisual}>
              {current.id === 'socratic' && (
                <div className={s.ladder}>
                  <div className={s.ladderStep}>
                    <span className={s.ladderIdx}>01</span>
                    <div>
                      <div className={s.ladderTitle}>{tr('识别起点，克制剧透')}</div>
                      <div className={s.ladderBody}>{tr('先定位你卡在“方差增长”而非公式本身，拒绝一次性倾倒整段教材。')}</div>
                    </div>
                  </div>
                  <div className={`${s.ladderStep} ${s.ladderStepActive}`}>
                    <span className={s.ladderIdx}>02</span>
                    <div>
                      <div className={s.ladderTitle}>{tr('抛出最小脚手架反问')}</div>
                      <div className={s.ladderBody}>{tr('“如果 512 个独立随机变量相加，它们的方差是保持 1，还是放大到 512？”')}</div>
                    </div>
                  </div>
                  <div className={s.ladderStep}>
                    <span className={s.ladderIdx}>03</span>
                    <div>
                      <div className={s.ladderTitle}>{tr('由你迈出最后一步推导')}</div>
                      <div className={s.ladderBody}>{tr('当你自己说出“所以要除以 √512 拉回方差”，系统才帮你总结规律并起草记忆卡。')}</div>
                    </div>
                  </div>
                </div>
              )}

              {current.id === 'feynman' && (
                <div className={s.feynmanBox}>
                  <div className={s.feynmanHeader}>
                    <span>{tr('学习者的大白话复述')}</span>
                    <Button size="sm" variant="secondary" onClick={() => setFeynmanFixed(v => !v)}>
                      {feynmanFixed ? tr('查看揪错前') : tr('查看补齐漏洞后')}
                    </Button>
                  </div>
                  {!feynmanFixed ? (
                    <>
                      <p className={s.feynmanText}>
                        {tr('“梯度消失就是反向传播的时候')}
                        <span className={s.feynmanFlag}>{tr('数值变得不稳定')}</span>
                        {tr('，所以前面层')}
                        <span className={s.feynmanFlag}>{tr('学得慢一些')}</span>
                        {tr('。”')}
                      </p>
                      <div className={s.feynmanCritique}>
                        <div className={s.critiqueRow}>
                          <span className={s.critiqueDot} />
                          <span>{tr('黑盒词揪出：「数值不稳定」太模糊——是每层链式求导连乘小于 1 的数，导致梯度指数级衰减趋近 0。')}</span>
                        </div>
                        <div className={s.critiqueRow}>
                          <span className={s.critiqueDot} />
                          <span>{tr('逻辑跳步：为什么会连乘？请用“10 个人传话每次声音减半”的类比重新讲一遍。')}</span>
                        </div>
                      </div>
                    </>
                  ) : (
                    <div className={s.feynmanPassed}>
                      <p className={s.feynmanText}>
                        {tr('“就像 10 个人接力传话，每人把音量打 0.2 折，传到第 1 个人时几乎听不见了——反向传播经过多层小于 1 的导数连乘，浅层参数收到的更新信号几乎归零。”')}
                      </p>
                      <div className={s.feynmanOk}>
                        <CheckCircle2 size={15} aria-hidden />
                        <span>{tr('费曼检验通过：无黑盒术语、因果闭环完整，已记为可追溯理解证据。')}</span>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {current.id === 'recall' && (
                <div className={s.recallDemo}>
                  <div className={s.recallStepsRow}>
                    {[tr('1. 遮罩自述'), tr('2. 核对缺口'), tr('3. 隔日独立复测')].map((label, idx) => (
                      <button
                        key={label}
                        type="button"
                        className={s.miniStepPill}
                        aria-pressed={recallStep === idx}
                        onClick={() => setRecallStep(idx as 0 | 1 | 2)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  <div className={s.recallStageCard}>
                    {recallStep === 0 && (
                      <p className={s.feynmanText}>
                        {tr('先合上原书与笔记：写出 TCP 三次握手为什么不能省成两次，以及缺少第三次确认会引发什么异常。')}
                      </p>
                    )}
                    {recallStep === 1 && (
                      <p className={s.feynmanText}>
                        {tr('对照核验：你准确写出了“防止滞留失效的旧 SYN 报文建立半开连接”，遗漏了“双向初始序列号同步”这一关键点，系统已标记为次日复测重点。')}
                      </p>
                    )}
                    {recallStep === 2 && (
                      <p className={s.feynmanText}>
                        {tr('72 小时延迟复测通过：无提示完整覆盖两个要点，该知识点五维证据环由 2/5 推进至 4/5。')}
                      </p>
                    )}
                    <div className={s.evidenceRings}>
                      {[tr('理解'), tr('复述'), tr('应用'), tr('辨析'), tr('延迟复测')].map((dim, i) => {
                        const lit = recallStep === 0 ? i < 1 : recallStep === 1 ? i < 3 : i < 4
                        return (
                          <span key={dim} className={s.ringChip} data-lit={lit || undefined}>
                            <span className={s.ringDot} />
                            {dim}
                          </span>
                        )
                      })}
                    </div>
                  </div>
                </div>
              )}

              {current.id === 'fsrs' && (
                <div className={s.fsrsChartWrap}>
                  <div className={s.fsrsLegend}>
                    <span className={s.legendItem}>
                      <span className={s.legendLineMuted} />
                      {tr('不复习的遗忘曲线')}
                    </span>
                    <span className={s.legendItem}>
                      <span className={s.legendLineLive} />
                      {tr('FSRS 动态间隔加固')}
                    </span>
                  </div>
                  <svg viewBox="0 0 420 185" className={s.fsrsSvg} role="img" aria-label={tr('FSRS 间隔重复记忆留存曲线示意图')}>
                    <line x1="28" y1="20" x2="28" y2="156" stroke="var(--mx-border-strong)" strokeWidth="1" />
                    <line x1="28" y1="156" x2="404" y2="156" stroke="var(--mx-border-strong)" strokeWidth="1" />
                    <line x1="28" y1="62" x2="404" y2="62" stroke="var(--mx-hairline)" strokeDasharray="4 4" strokeWidth="1" />
                    <text x="34" y="56" fill="var(--mx-text-4)" fontSize="9.5" fontFamily="var(--mx-font-mono)">90% TARGET</text>
                    <path
                      d="M 28 28 Q 95 112 200 138 T 400 150"
                      fill="none"
                      stroke="var(--mx-text-4)"
                      strokeWidth="1.6"
                      strokeDasharray="5 4"
                      opacity="0.7"
                    />
                    <path
                      className={s.animatedCurve}
                      d="M 28 28 Q 62 66 86 78 L 86 30 Q 134 58 176 70 L 176 28 Q 245 48 296 60 L 296 26 Q 350 38 400 46"
                      fill="none"
                      stroke="var(--mx-success)"
                      strokeWidth="2.4"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                    {[
                      { x: 86, y: 30, label: '1d' },
                      { x: 176, y: 28, label: '4d' },
                      { x: 296, y: 26, label: '14d' },
                    ].map((pt, idx) => (
                      <g key={pt.label}>
                        <circle
                          cx={pt.x}
                          cy={pt.y}
                          r="8"
                          fill="var(--mx-live)"
                          opacity="0.18"
                          className={s.pulseRing}
                          style={{ animationDelay: `${idx * 0.45}s` }}
                        />
                        <circle cx={pt.x} cy={pt.y} r="3.6" fill="var(--mx-live)" />
                        <text
                          x={pt.x}
                          y="172"
                          textAnchor="middle"
                          fill="var(--mx-text-3)"
                          fontSize="10"
                          fontFamily="var(--mx-font-mono)"
                        >
                          {pt.label}
                        </text>
                      </g>
                    ))}
                    <text x="396" y="172" textAnchor="end" fill="var(--mx-text-3)" fontSize="10" fontFamily="var(--mx-font-mono)">30d+</text>
                  </svg>
                  <p className={s.miniHint}>
                    {tr('每次复习都在记忆即将跌破 90% 留存率时精准触发，间隔自动从 1 天拉长到 4 天、14 天、30 天+。')}
                  </p>
                </div>
              )}

              {current.id === 'pomodoro' && (
                <div className={s.dialDemo}>
                  <div className={s.dialInstrument}>
                    <svg viewBox="0 0 132 132" className={s.dialSvg} aria-hidden="true">
                      <circle cx="66" cy="66" r="52" fill="none" stroke="var(--mx-hairline)" strokeWidth="5" />
                      <circle
                        cx="66"
                        cy="66"
                        r="52"
                        fill="none"
                        stroke="var(--mx-live)"
                        strokeWidth="5"
                        strokeLinecap="round"
                        strokeDasharray={dialCircumference}
                        strokeDashoffset={dialCircumference * (1 - dialProgress)}
                        transform="rotate(-90 66 66)"
                        className={s.dialProgressArc}
                      />
                      <g className={pomodoroRunning ? s.dialNeedleSpin : undefined} style={{ transformOrigin: '66px 66px' }}>
                        <circle cx="66" cy="14" r="3.5" fill="var(--mx-ink)" />
                      </g>
                    </svg>
                    <div className={s.dialReadout}>
                      <span className={s.dialTime}>{mm}:{ss}</span>
                      <span className={s.dialSub}>{tr('墨砚日晷')}</span>
                    </div>
                  </div>

                  <div className={s.dialInfo}>
                    <div className={s.dialTopic}>{tr('绑定任务：第 3 章 · 注意力机制精读')}</div>
                    <div className={s.sealStrip}>
                      <span className={s.miniHint}>{tr('今日专注印记')}</span>
                      <div className={s.sealDots}>
                        {[1, 2, 3, 4].map(i => (
                          <span key={i} className={s.sealStamp} data-filled={i <= seals || undefined}>
                            {i <= seals ? tr('印') : ''}
                          </span>
                        ))}
                      </div>
                    </div>
                    <div className={s.dialActions}>
                      <Button size="sm" variant="secondary" onClick={() => setPomodoroRunning(v => !v)}>
                        {pomodoroRunning ? tr('暂停日晷') : tr('继续计时')}
                      </Button>
                      <Button size="sm" variant="primary" onClick={() => setSeals(v => (v >= 4 ? 1 : v + 1))}>
                        {tr('模拟落印 +1')}
                      </Button>
                    </div>
                  </div>
                </div>
              )}

              {current.id === 'visual' && (
                <div className={s.diagramDemo}>
                  <svg viewBox="0 0 420 170" className={s.diagramSvg} role="img" aria-label={tr('对话内自动渲染的原理图解示意')}>
                    <defs>
                      <marker id="mxArrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                        <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--mx-text-3)" />
                      </marker>
                    </defs>
                    <path className={s.flowLine} d="M 108 55 L 156 55" stroke="var(--mx-text-3)" strokeWidth="1.5" markerEnd="url(#mxArrow)" />
                    <path className={s.flowLine} d="M 256 55 L 304 55" stroke="var(--mx-text-3)" strokeWidth="1.5" markerEnd="url(#mxArrow)" />
                    <path className={s.flowLine} d="M 206 82 L 206 116" stroke="var(--mx-evidence)" strokeWidth="1.5" strokeDasharray="4 3" markerEnd="url(#mxArrow)" />
                    <circle r="3.2" fill="var(--mx-live)">
                      <animateMotion dur="2.4s" repeatCount="indefinite" path="M 108 55 L 156 55 M 256 55 L 304 55" />
                    </circle>
                    <rect x="16" y="30" width="90" height="50" rx="10" fill="var(--mx-surface)" stroke="var(--mx-border-strong)" />
                    <text x="61" y="52" textAnchor="middle" fill="var(--mx-text)" fontSize="11.5" fontWeight="600">Q · Kᵀ</text>
                    <text x="61" y="68" textAnchor="middle" fill="var(--mx-text-3)" fontSize="9.5">d_k = 512</text>

                    <rect x="158" y="30" width="96" height="50" rx="10" fill="var(--mx-evidence-soft)" stroke="var(--mx-evidence-line)" />
                    <text x="206" y="52" textAnchor="middle" fill="var(--mx-evidence)" fontSize="11.5" fontWeight="650">÷ √d_k</text>
                    <text x="206" y="68" textAnchor="middle" fill="var(--mx-text-2)" fontSize="9.5">Var → 1.0</text>

                    <rect x="306" y="30" width="98" height="50" rx="10" fill="var(--mx-success-soft)" stroke="var(--mx-success)" />
                    <text x="355" y="52" textAnchor="middle" fill="var(--mx-success)" fontSize="11.5" fontWeight="650">Softmax</text>
                    <text x="355" y="68" textAnchor="middle" fill="var(--mx-text-2)" fontSize="9.5">Stable Grad</text>

                    <rect x="116" y="120" width="180" height="34" rx="8" fill="var(--mx-raised)" stroke="var(--mx-border)" />
                    <text x="206" y="141" textAnchor="middle" fill="var(--mx-text-2)" fontSize="10.5">/diagram + Mermaid / SVG</text>
                  </svg>
                  <p className={s.miniHint}>
                    {tr('支持在对话中一键调用 /mindmap、/diagram、/compare、/deepread 等 10 个内置学习 Skill，自动渲染可缩放图表。')}
                  </p>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Right angled 3D wing card */}
        <button
          type="button"
          className={`${s.deckWing} ${s.deckWingRight}`}
          onClick={() => setActiveIdx(nextIdx)}
          aria-label={nextItem.title}
        >
          <span className={s.deckWingTag}>{nextItem.tag}</span>
          <span className={s.deckWingTitle}>{nextItem.title}</span>
          <span className={s.deckWingSub}>{nextItem.subtitle}</span>
        </button>
      </div>
    </div>
  )
}
