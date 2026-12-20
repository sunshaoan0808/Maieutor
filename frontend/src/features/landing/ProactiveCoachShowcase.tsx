import { useState } from 'react'
import {
  BellRing,
  Bot,
  MoonStar,
  Radio,
  ShieldCheck,
  Sparkles,
  Wrench,
} from 'lucide-react'
import { BrandMark } from '../../ui'
import { tr, useLocaleStore } from '../../i18n'
import { handleSpotlightMove, handleTiltLeave, handleTiltMove } from './useSpotlight'
import s from './landing.module.css'

type OrbitNodeId = 'materials' | 'wrong' | 'due' | 'silent' | 'suggest' | 'plan' | 'sleep'

export function ProactiveCoachShowcase() {
  useLocaleStore(st => st.locale)
  const [selected, setSelected] = useState<OrbitNodeId>('silent')

  const innerSatellites: Array<{ id: OrbitNodeId; angle: number; label: string }> = [
    { id: 'materials', angle: 0, label: tr('教材') },
    { id: 'wrong', angle: 120, label: tr('错题') },
    { id: 'due', angle: 240, label: tr('复习') },
  ]

  const outerSatellites: Array<{ id: OrbitNodeId; angle: number; label: string }> = [
    { id: 'silent', angle: 45, label: tr('备下一课') },
    { id: 'suggest', angle: 135, label: tr('提醒我') },
    { id: 'plan', angle: 225, label: tr('调计划') },
    { id: 'sleep', angle: 315, label: tr('看笔记') },
  ]

  const detailMap: Record<OrbitNodeId, { tag: string; headline: string; body: string }> = {
    materials: {
      tag: tr('回到原书'),
      headline: tr('「书上也是这么说的吗？」'),
      body: tr('点开讲解里的页码，把第 86 页的原话和你的理解放在一起看。'),
    },
    wrong: {
      tag: tr('回看原答'),
      headline: tr('「我当时为什么选了最后一轮？」'),
      body: tr('上次的答案和讲评都在。先分清你看的是哪条线，再决定要不要重做。'),
    },
    due: {
      tag: tr('到期复习'),
      headline: tr('「这道题我不是刚做过吗？」'),
      body: tr('如果到期的错题和记忆卡来自同一道原题，独立答对一次，可以一起记上。'),
    },
    silent: {
      tag: tr('课后备课'),
      headline: tr('下次换一张图，不能光记着「第 8 轮」。'),
      body: tr('教练可以沿用昨天的例子，换一组曲线。最低点挪到第 5 轮，你还会选第 8 轮吗？'),
    },
    suggest: {
      tag: tr('学习提醒'),
      headline: tr('「上次那两条线，要不要合上书再讲一遍？」'),
      body: tr('收到提醒时，可以现在开始，也可以稍后再学，或者告诉教练这次不用了。'),
    },
    plan: {
      tag: tr('调整安排'),
      headline: tr('「这周很忙，能少排一点吗？」'),
      body: tr('教练可以先起草新安排。你看过、点头了，再改原来的计划。'),
    },
    sleep: {
      tag: tr('夜间读笔记'),
      headline: tr('「训练越久，效果一定越好。」'),
      body: tr('夜间用主模型轻读你的笔记并结合教材蒸馏边界，次日拿第 8 轮之后那段曲线抛个反例请你再想想，原笔记留给你自己改。'),
    },
  }

  const activeDetail = detailMap[selected]

  const pillars = [
    {
      num: '01',
      icon: <Radio size={16} aria-hidden />,
      title: tr('你在专注，先不打扰'),
      desc: tr('开启主动教练后，有复习到期可以提醒。正读到关键处，提醒就先等等。'),
    },
    {
      num: '02',
      icon: <Wrench size={16} aria-hidden />,
      title: tr('讲到一半，发现方向偏了'),
      desc: tr('不用等长答案写完。补一句「公式我懂，讲讲为什么」，教练就能换个方向讲。'),
    },
    {
      num: '03',
      icon: <Bot size={16} aria-hidden />,
      title: tr('常用能力渐进披露，教练每天自复盘'),
      desc: tr('不再把几十条硬规则塞进提示词：教练按需调用工具与蒸馏骨架，每天零额外 Token 复盘使用习惯，你常用的能力越用越顺手。'),
    },
    {
      num: '04',
      icon: <MoonStar size={16} aria-hidden />,
      title: tr('夜间读笔记 + 静默蒸馏反例追问'),
      desc: tr('比如你写了「训练越久越好」。教练结合教材蒸馏边界，次日找个反例请你再想想，原笔记绝不擅自篡改。'),
    },
  ]

  return (
    <div className={s.coachGrid}>
      {/* Left: Dual-Ring Orbital Agent Radar */}
      <div
        className={`${s.orbitConsole} ${s.spotCard}`}
        role="region"
        aria-label={tr('教练怎样跟进这节课')}
        onPointerMove={handleSpotlightMove}
      >
        <div className={s.agentConsoleTop}>
          <div className={s.agentStatus}>
            <span className={s.agentStatusPulse} aria-hidden="true" />
            <span>{tr('教练怎样跟进这节课')}</span>
          </div>
          <span className={s.orbSafetyTag}>
            <ShieldCheck size={13} aria-hidden />
            <span>{tr('提醒可调整')}</span>
          </span>
        </div>

        <div className={s.orbitArena}>
          {/* Decorative radar rings */}
          <div className={s.radarRingOuter} aria-hidden="true" />
          <div className={s.radarRingInner} aria-hidden="true" />
          <div className={s.radarSweep} aria-hidden="true" />

          {/* Outer Orbit Track (counter-clockwise) */}
          <div className={s.orbitTrackOuter}>
            {outerSatellites.map(sat => (
              <div
                key={sat.id}
                className={s.orbitArmOuter}
                style={{ transform: `rotate(${sat.angle}deg)` }}
              >
                <button
                  type="button"
                  className={s.orbitSatOuter}
                  data-selected={selected === sat.id || undefined}
                  aria-pressed={selected === sat.id}
                  style={{ '--mx-sat-angle': `${-sat.angle}deg` } as React.CSSProperties}
                  onMouseEnter={() => setSelected(sat.id)}
                  onClick={() => setSelected(sat.id)}
                >
                  <span className={s.satDotLive} />
                  <span>{sat.label}</span>
                </button>
              </div>
            ))}
          </div>

          {/* Inner Orbit Track (clockwise) */}
          <div className={s.orbitTrackInner}>
            {innerSatellites.map(sat => (
              <div
                key={sat.id}
                className={s.orbitArmInner}
                style={{ transform: `rotate(${sat.angle}deg)` }}
              >
                <button
                  type="button"
                  className={s.orbitSatInner}
                  data-selected={selected === sat.id || undefined}
                  aria-pressed={selected === sat.id}
                  style={{ '--mx-sat-angle': `${-sat.angle}deg` } as React.CSSProperties}
                  onMouseEnter={() => setSelected(sat.id)}
                  onClick={() => setSelected(sat.id)}
                >
                  <span className={s.satDotAmber} />
                  <span>{sat.label}</span>
                </button>
              </div>
            ))}
          </div>

          {/* Center Breathing Coach Orb */}
          <div className={s.orbitCenterOrb}>
            <span className={s.orbRingOuter} aria-hidden="true" />
            <span className={s.orbRingInner} aria-hidden="true" />
            <div className={s.orbCoreLg}>
              <BrandMark size={26} spark sparkTone="live" />
            </div>
            <span className={s.orbSparkBadge} aria-hidden="true">
              <Sparkles size={11} />
            </span>
          </div>
        </div>

        {/* Active Satellite Readout Bubble */}
        <div key={selected} className={s.orbitReadout} aria-live="polite">
          <div className={s.orbBubbleTop}>
            <span className={s.orbBubbleTag}>
              <BellRing size={12} aria-hidden />
              <span>{activeDetail.tag}</span>
            </span>
            <span className={s.miniHint}>{tr('点上面的词看看')}</span>
          </div>
          <div className={s.orbitReadoutTitle}>{activeDetail.headline}</div>
          <p className={s.orbitReadoutBody}>{activeDetail.body}</p>
        </div>
      </div>

      {/* Right: 4 Interactive 3D Tilt Pillars */}
      <div className={s.coachPillars}>
        {pillars.map(item => (
          <article
            key={item.title}
            className={`${s.coachPillarCard} ${s.spotCard} ${s.tiltCard}`}
            onPointerMove={e => handleTiltMove(e, 4.5)}
            onPointerLeave={handleTiltLeave}
          >
            <div className={s.coachPillarHead}>
              <span className={s.coachPillarIcon}>{item.icon}</span>
              <h3 className={s.coachPillarTitle}>{item.title}</h3>
              <span className={s.pillarNum}>{item.num}</span>
            </div>
            <p className={s.coachPillarDesc}>{item.desc}</p>
          </article>
        ))}
      </div>
    </div>
  )
}
