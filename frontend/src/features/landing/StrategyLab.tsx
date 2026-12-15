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

export type StrategyId = 'socratic' | 'feynman' | 'recall' | 'fsrs' | 'visual'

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

  const [activeIdx, setActiveIdx] = useState(1)
  const [feynmanFixed, setFeynmanFixed] = useState(false)
  const [recallStep, setRecallStep] = useState<0 | 1 | 2>(1)

  const strategies: StrategyMeta[] = [
    {
      id: 'socratic',
      tag: tr('想一想'),
      title: tr('苏格拉底追问'),
      subtitle: tr('先留一步给你想'),
      howItWorks: tr('先说说你是怎么想的。教练可以从你卡住的一步追问，或换个反例，让你自己推下去。'),
      systemIntegration: tr('遇到陌生术语，可以划词在小窗追问，回来继续原来的推导。'),
    },
    {
      id: 'feynman',
      tag: tr('费曼学习法'),
      title: tr('换你来讲'),
      subtitle: tr('不用术语，能讲明白吗？'),
      howItWorks: tr('「多练几遍就会了」听着很对。可要是只背熟了答案呢？教练会挑出你没讲清的那半句。'),
      systemIntegration: tr('试着讲给没听过这节课的人。说到一半卡住了，就从这里补。'),
    },
    {
      id: 'recall',
      tag: tr('主动回忆'),
      title: tr('合上书回忆'),
      subtitle: tr('隔几天，再独立做一次'),
      howItWorks: tr('答案先盖住，自己说一遍。漏掉的那一点，比已经记住的十句更值得回头看。'),
      systemIntegration: tr('如果刚看过提示，先留一次自己做的机会。'),
    },
    {
      id: 'fsrs',
      tag: tr('间隔复习'),
      title: tr('记忆卡'),
      subtitle: tr('按每次回忆的难度调整复习间隔'),
      howItWorks: tr('想了很久才记起来的卡片，和脱口而出的卡片，可以有不同的下次复习时间。'),
      systemIntegration: tr('在小窗里刚问明白的词，也能留成一张卡。'),
    },
    {
      id: 'visual',
      tag: tr('图解'),
      title: tr('画出关键一步'),
      subtitle: tr('看看中间到底发生了什么'),
      howItWorks: tr('公式里的每个字都认识，连起来却看不懂？让教练画出前后几步。'),
      systemIntegration: tr('想把整章串起来，还能换成可以自己改的导图。'),
    },
  ]

  const total = strategies.length
  const current = strategies[activeIdx]
  const prevIdx = (activeIdx - 1 + total) % total
  const nextIdx = (activeIdx + 1) % total
  const prevItem = strategies[prevIdx]
  const nextItem = strategies[nextIdx]

  const iconFor = (id: StrategyId) => {
    switch (id) {
      case 'socratic': return <HelpCircle size={15} aria-hidden />
      case 'feynman': return <MessageSquareQuote size={15} aria-hidden />
      case 'recall': return <Brain size={15} aria-hidden />
      case 'fsrs': return <RefreshCw size={15} aria-hidden />
      case 'visual': return <GitBranch size={15} aria-hidden />
    }
  }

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
                      <div className={s.ladderTitle}>{tr('你的想法')}</div>
                      <div className={s.ladderBody}>{tr('「训练误差还在降，为什么要停？」')}</div>
                    </div>
                  </div>
                  <div className={`${s.ladderStep} ${s.ladderStepActive}`}>
                    <span className={s.ladderIdx}>02</span>
                    <div>
                      <div className={s.ladderTitle}>{tr('教练只追问一步')}</div>
                      <div className={s.ladderBody}>{tr('「如果明天考的都是没见过的题，你会看哪条线？」')}</div>
                    </div>
                  </div>
                  <div className={s.ladderStep}>
                    <span className={s.ladderIdx}>03</span>
                    <div>
                      <div className={s.ladderTitle}>{tr('你自己找到了理由')}</div>
                      <div className={s.ladderBody}>{tr('「得看验证误差。它已经在往上走了。」')}</div>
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
                        {tr('“模型在练习题上错得更少了，所以')}
                        <span className={s.feynmanFlag}>{tr('考试也一定更好')}</span>
                        {tr('。”')}
                      </p>
                      <div className={s.feynmanCritique}>
                        <div className={s.critiqueRow}>
                          <span className={s.critiqueDot} />
                          <span>{tr('练习题答得更好，这一点你说对了。')}</span>
                        </div>
                        <div className={s.critiqueRow}>
                          <span className={s.critiqueDot} />
                          <span>{tr('但练习题它见过。如果换成没见过的题呢？')}</span>
                        </div>
                      </div>
                    </>
                  ) : (
                    <div className={s.feynmanPassed}>
                      <p className={s.feynmanText}>
                        {tr('“熟题做得好，可能只是背住了。换一套没练过的题，才看得出是不是真的会。”')}
                      </p>
                      <div className={s.feynmanOk}>
                        <CheckCircle2 size={15} aria-hidden />
                        <span>{tr('这次你补上了关键条件：要看没练过的题。')}</span>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {current.id === 'recall' && (
                <div className={s.recallDemo}>
                  <div className={s.recallStepsRow}>
                    {[tr('先回忆'), tr('看漏了什么'), tr('隔天再试')].map((label, idx) => (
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
                        {tr('合上书，不看图。两条线怎么走，你会开始担心模型只记住了熟题？')}
                      </p>
                    )}
                    {recallStep === 1 && (
                      <p className={s.feynmanText}>
                        {tr('你记得训练误差在下降。还要看另一条线：验证误差是不是持续上升？')}
                      </p>
                    )}
                    {recallStep === 2 && (
                      <p className={s.feynmanText}>
                        {tr('换一组新数据：训练误差还在降，验证误差也在降。还能用昨天的理由叫停吗？')}
                      </p>
                    )}
                    <div className={s.evidenceRings}>
                      {[tr('回忆'), tr('对照'), tr('换题')].map((dim, i) => {
                        const lit = i === recallStep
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
                      {tr('隔一段时间再回忆')}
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
                    {tr('曲线与时间仅为示意，实际间隔取决于每张卡的复习记录和设置。')}
                  </p>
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
                    <text x="206" y="141" textAnchor="middle" fill="var(--mx-text-2)" fontSize="10.5">{tr('为什么是平方根？')}</text>
                  </svg>
                  <p className={s.miniHint}>
                    {tr('中间这一步，控制了分数的波动。')}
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

export function FocusTimer() {
  const [seconds, setSeconds] = useState(14 * 60 + 28)
  const [running, setRunning] = useState(() => !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)
  const [seals, setSeals] = useState(2)
  const circumference = 2 * Math.PI * 52
  const twoDigits = (n: number) => String(n).padStart(2, '0')

  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => setSeconds(prev => prev <= 1 ? 25 * 60 : prev - 1), 1000)
    return () => window.clearInterval(timer)
  }, [running])

  return (
    <article className={`${s.bentoCard} ${s.focusTimer}`}>
      <div className={s.bentoCardHead}>
        <span className={s.bentoIcon}><Timer size={16} aria-hidden /></span>
        <span className={s.bentoKicker}>{tr('番茄钟')}</span>
      </div>
      <h3 className={s.bentoTitle}>{tr('带着这一章去专注')}</h3>
      <p className={s.bentoDesc}>{tr('计时连着正在读的章节。回看学习报告，就知道时间花在哪儿了。')}</p>
      <div className={s.dialDemo}>
        <div className={s.dialInstrument}>
          <svg viewBox="0 0 132 132" className={s.dialSvg} aria-hidden="true">
            <circle cx="66" cy="66" r="52" fill="none" stroke="var(--mx-hairline)" strokeWidth="5" />
            <circle cx="66" cy="66" r="52" fill="none" stroke="var(--mx-live)" strokeWidth="5" strokeLinecap="round"
              strokeDasharray={circumference} strokeDashoffset={circumference * seconds / (25 * 60)}
              transform="rotate(-90 66 66)" className={s.dialProgressArc} />
            <g className={running ? s.dialNeedleSpin : undefined} style={{ transformOrigin: '66px 66px' }}>
              <circle cx="66" cy="14" r="3.5" fill="var(--mx-ink)" />
            </g>
          </svg>
          <div className={s.dialReadout}>
            <span className={s.dialTime}>{twoDigits(Math.floor(seconds / 60))}:{twoDigits(seconds % 60)}</span>
            <span className={s.dialSub}>{tr('墨砚日晷')}</span>
          </div>
        </div>
        <div className={s.dialInfo}>
          <div className={s.dialTopic}>{tr('第 3 章 · 注意力机制精读')}</div>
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
            <Button size="sm" variant="secondary" onClick={() => setRunning(v => !v)}>
              {running ? tr('暂停日晷') : tr('继续计时')}
            </Button>
            <Button size="sm" variant="primary" onClick={() => setSeals(v => v >= 4 ? 1 : v + 1)}>
              {tr('模拟落印 +1')}
            </Button>
          </div>
        </div>
      </div>
    </article>
  )
}
