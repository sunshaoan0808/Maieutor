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
  const [selected, setSelected] = useState<OrbitNodeId>('suggest')

  const innerSatellites: Array<{ id: OrbitNodeId; angle: number; label: string }> = [
    { id: 'materials', angle: 20, label: tr('资料索引') },
    { id: 'wrong', angle: 140, label: tr('错题盲点') },
    { id: 'due', angle: 260, label: tr('到期复习') },
  ]

  const outerSatellites: Array<{ id: OrbitNodeId; angle: number; label: string }> = [
    { id: 'silent', angle: 45, label: tr('静默备课') },
    { id: 'suggest', angle: 135, label: tr('温和轻推') },
    { id: 'plan', angle: 225, label: tr('方案提案') },
    { id: 'sleep', angle: 315, label: tr('睡眠整理') },
  ]

  const detailMap: Record<OrbitNodeId, { tag: string; headline: string; body: string }> = {
    materials: {
      tag: 'INPUT · RAG',
      headline: tr('感知资料进度与未读断点'),
      body: tr('持续追踪你在 PDF 资料与专题文件夹中的阅读页码和未消化段落，关联出最需要巩固的原书依据 [P.4]。'),
    },
    wrong: {
      tag: 'INPUT · MISTAKES',
      headline: tr('捕捉重复混淆与薄弱盲点'),
      body: tr('识别 48 小时前在对话或划词小窗中暴露的「√d_k 方差缩放」盲点，避免错一次就石沉大海。'),
    },
    due: {
      tag: 'INPUT · FSRS',
      headline: tr('监测即将跌破 90% 的记忆曲线'),
      body: tr('发现 3 张 FSRS 记忆卡即将进入遗忘临界点，结合你的高效时段安排低压力复测。'),
    },
    silent: {
      tag: 'TIER 02 · PREPARE SILENTLY',
      headline: tr('静默备课 · 零打扰预热'),
      body: tr('在后台提前备好复习热身题与原文线索，不弹任何打断提示，等你进入学习舱即刻可用。'),
    },
    suggest: {
      tag: 'TIER 03 · GENTLE NUDGE',
      headline: tr('“48h 前卡住的 √d_k 推导已到黄金复测点，花 3 分钟闭卷复述一遍？”'),
      body: tr('策略门控核验通过：证据链完整且处于晚间专注窗口，由悬浮伙伴球弹出克制气泡，附「开始 / 稍后 / 不用」反馈闭环。'),
    },
    plan: {
      tag: 'TIER 04 · PROPOSE PLAN',
      headline: tr('进度停滞时主动起草调整方案'),
      body: tr('当连续数日未推进路线节点时，教练起草轻量化的节奏调整草案，经你预览拍板后才生效。'),
    },
    sleep: {
      tag: 'IDLE · CONSOLIDATION',
      headline: tr('夜间睡眠记忆整理'),
      body: tr('空闲时段自动提炼你的高效时段、顺手专注块长与易错习惯；涉及方向改变或冲突时必先请你确认。'),
    },
  }

  const activeDetail = detailMap[selected]

  const pillars = [
    {
      num: '01',
      icon: <Radio size={16} aria-hidden />,
      title: tr('后台主动巡检 · 四档克制决策'),
      desc: tr('教练定期评估你的到期复习、断点进度与错题风险，严格依据可核验证据在「忽略 / 静默备课 / 温和轻推 / 方案提案」间选择，遵守免打扰时段与每日预算红线。'),
    },
    {
      num: '02',
      icon: <Wrench size={16} aria-hidden />,
      title: tr('多工具自主编排 · 实时插队纠偏'),
      desc: tr('回答前自主检索资料库、错题本、掌握度与联网搜索，思考与工具轨迹全程可视化；执行中途支持 Ctrl+Enter 实时插队纠偏与中断续跑。'),
    },
    {
      num: '03',
      icon: <Bot size={16} aria-hidden />,
      title: tr('全站随行教练伙伴球 & 定制人设'),
      desc: tr('悬浮随行于每一页的教练伙伴球，可自由拖拽吸附、定制形象与专属语录人设；学习中途随时点开侧边快聊，不跳离当前资料或番茄钟。'),
    },
    {
      num: '04',
      icon: <MoonStar size={16} aria-hidden />,
      title: tr('夜间睡眠记忆整理 · 越用越懂你'),
      desc: tr('空闲或夜间自动沉淀你的高效时段、专注块长与易错习惯；常规偏好静默生效，涉及长期方向变动或冲突时必先请你拍板。'),
    },
  ]

  return (
    <div className={s.coachGrid}>
      {/* Left: Dual-Ring Orbital Agent Radar */}
      <div
        className={`${s.orbitConsole} ${s.spotCard}`}
        role="region"
        aria-label={tr('主动性学习教练 Agent 实时运转演示')}
        onPointerMove={handleSpotlightMove}
      >
        <div className={s.agentConsoleTop}>
          <div className={s.agentStatus}>
            <span className={s.agentStatusPulse} aria-hidden="true" />
            <span>{tr('主动教练双环轨道 · 悬停或点击卫星查看')}</span>
          </div>
          <span className={s.orbSafetyTag}>
            <ShieldCheck size={13} aria-hidden />
            <span>{tr('不自动改写数据')}</span>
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
        <div key={selected} className={s.orbitReadout}>
          <div className={s.orbBubbleTop}>
            <span className={s.orbBubbleTag}>
              <BellRing size={12} aria-hidden />
              <span>{activeDetail.tag}</span>
            </span>
            <span className={s.miniHint}>{tr('悬停或点击轨道节点切换')}</span>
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
