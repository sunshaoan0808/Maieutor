import { useState } from 'react'
import {
  BookOpen,
  Brain,
  Compass,
  Database,
  FileSearch,
  Layers,
  RotateCw,
  Route,
  Sparkles,
  Waypoints,
} from 'lucide-react'
import { tr, useLocaleStore } from '../../i18n'
import { TourSection } from './TourSection'
import { FocusTimer } from './StrategyLab'
import { handleSpotlightMove } from './useSpotlight'
import s from './landing.module.css'

interface NebulaNode {
  id: string
  x: number
  y: number
  r: number
  level: 1 | 2 | 3 | 4 | 5
  label: string
  links: string[]
}

export function KnowledgeTour() {
  useLocaleStore(st => st.locale)
  return (
    <TourSection id="systems" icon={Waypoints} label={tr('学习工具')}
      title={tr('读得进去，也找得到方向。')}
      summary={tr('想专心读完一章，或是回头补一块基础，手边就有合适的工具。')}>
      <div className={s.toolbox}>
        <FocusTimer />
        <ConceptMap />
      </div>
      <StudyTools />
    </TourSection>
  )
}

function conceptNodes(): NebulaNode[] {
  return [
    { id: 'linear', x: 54, y: 42, r: 9, level: 5, label: tr('矩阵点积'), links: ['variance', 'attention'] },
    { id: 'variance', x: 152, y: 28, r: 10, level: 4, label: tr('方差缩放'), links: ['linear', 'attention', 'softmax'] },
    { id: 'attention', x: 162, y: 98, r: 13, level: 4, label: tr('缩放点积注意力'), links: ['linear', 'variance', 'softmax', 'multihead'] },
    { id: 'softmax', x: 266, y: 44, r: 10, level: 3, label: tr('Softmax 饱和'), links: ['variance', 'attention', 'grad'] },
    { id: 'multihead', x: 274, y: 120, r: 11, level: 2, label: tr('多头注意力'), links: ['attention', 'grad'] },
    { id: 'grad', x: 356, y: 80, r: 9, level: 2, label: tr('梯度稳定性'), links: ['softmax', 'multihead'] },
  ]

}

const edges: Array<[string, string]> = [
    ['linear', 'variance'],
    ['linear', 'attention'],
    ['variance', 'attention'],
    ['variance', 'softmax'],
    ['attention', 'softmax'],
    ['attention', 'multihead'],
    ['softmax', 'grad'],
    ['multihead', 'grad'],
  ]

export function BookTour() {
  useLocaleStore(st => st.locale)
  return (
    <TourSection id="rag" icon={Layers} label={tr('读一本厚教材')}
      title={tr('想读第三章，就从第三章开始。')}
      summary={tr('不用先把整本书拆成小文件。选中想读的章节，教练优先准备这一章，回答里有页码就能点回原文。')}>
      <BookPages />
    </TourSection>
  )
}

function readingSteps() {
  return [
    {
      num: '01',
      icon: <Database size={16} aria-hidden />,
      title: tr('导入资料'),
      desc: tr('导入教材或整份资料夹，先从目录找到想读的章节。'),
      badge: tr('目录已就绪'),
    },
    {
      num: '02',
      icon: <Layers size={16} aria-hidden />,
      title: tr('优先准备当前章'),
      desc: tr('文字能选中的 PDF，可以先读这一章，剩下的慢慢准备。'),
      badge: tr('优先处理 · 3.2'),
    },
    {
      num: '03',
      icon: <FileSearch size={16} aria-hidden />,
      title: tr('带着问题找原文'),
      desc: tr('问“点积为什么要缩放？”，从已准备好的章节里找依据。'),
      badge: tr('找到相关段落'),
    },
    {
      num: '04',
      icon: <BookOpen size={16} aria-hidden />,
      title: tr('点引用回到书里'),
      desc: tr('讲解附有页码时，点引用即可在旁边打开对应的原文。'),
      badge: tr('查看原文 · 第 4 页'),
    },
  ]

}

function studyTools() {
  return [
    {
      id: 'roadmap',
      icon: <Route size={18} aria-hidden />,
      kicker: tr('学习路线画布'),
      title: tr('先商量学什么，再决定怎么验收'),
      frontSummary: tr('阶段目标、先修顺序和检验方式放在同一条路线上。'),
      backDesc: tr('让教练按目标起草学习路线，先看草案再决定是否采用。完成任务后，还能通过练习检查自己能不能用出来。'),
      metric: tr('路线草案'),
    },
    {
      id: 'today',
      icon: <Compass size={18} aria-hidden />,
      kicker: tr('今日单点聚焦'),
      title: tr('今天时间少，先做哪一件？'),
      frontSummary: tr('结合上次进度和到期复习，给你一个起点。'),
      backDesc: tr('打开「今天」，先看教练建议从哪一步开始。时间不够，选「只有 10 分钟」；有别的打算，就改下次重点。'),
      metric: tr('调整安排'),
    },
    {
      id: 'memory',
      icon: <Brain size={18} aria-hidden />,
      kicker: tr('长期学习记忆 & 洞察'),
      title: tr('教练记下了什么，随时能查'),
      frontSummary: tr('学习偏好和容易混淆的概念，都可以回头核对。'),
      backDesc: tr('小结里有原话出处的条目可以点回去看。发现误判，就把这条错题或复习卡移出。'),
      metric: tr('核对记录'),
    },
    {
      id: 'skills',
      icon: <Sparkles size={18} aria-hidden />,
      kicker: tr('自定义学习方法'),
      title: tr('习惯的学法，留着下次用'),
      frontSummary: tr('想精读、做对照，或先测一测，都能选。'),
      backDesc: tr('也可以导入自己整理的学习方法，下一次换本书，照样能用。'),
      metric: tr('我的学法'),
    },
  ]
}

function BookPages() {
  const ragSteps = readingSteps()
  const [selectedRag, setSelectedRag] = useState(1)
  return (
          <div className={s.ragSplit}>
            {/* Left: vertical luminous conduit stepper */}
            <div className={s.ragRail}>
              <div className={s.ragVerticalLine} aria-hidden="true">
                <span className={s.ragVerticalBeam} />
              </div>
              {ragSteps.map((step, idx) => (
                <button
                  key={step.num}
                  type="button"
                  className={`${s.ragRailItem} ${s.spotCard}`}
                  data-selected={selectedRag === idx || undefined}
                  aria-pressed={selectedRag === idx}
                  onMouseEnter={() => setSelectedRag(idx)}
                  onClick={() => setSelectedRag(idx)}
                  onPointerMove={handleSpotlightMove}
                >
                  <span className={s.ragIcon}>{step.icon}</span>
                  <span className={s.ragRailText}>
                    <span className={s.ragRailHead}>
                      <span className={s.ragNodeTitle}>{step.title}</span>
                      <span className={s.ragStepNum}>{step.num}</span>
                    </span>
                    <span className={s.ragNodeDesc}>{step.desc}</span>
                  </span>
                </button>
              ))}
            </div>

            {/* Right: Laser-Scanning Document Perspective Stage */}
            <div className={`${s.scannerGlass} ${s.spotCard}`} onPointerMove={handleSpotlightMove}>
              <div className={s.scannerLaser} aria-hidden="true" />
              <div className={s.scannerTop}>
                <span className={s.scannerDocName}>{tr('注意力机制 · 示例讲义')}</span>
                <span className={s.scannerBadge}>{ragSteps[selectedRag].badge}</span>
              </div>

              <div className={s.scannerChunks}>
                <div className={s.scannerChunk} data-hit={selectedRag === 0 || undefined}>
                  <div className={s.chunkMeta}>
                    <span>§ 3.1</span>
                    <span>[P.3]</span>
                  </div>
                  <p className={s.chunkLine}>
                    Encoder and Decoder Stacks — N = 6 identical layers with residual connections and layer normalization.
                  </p>
                </div>

                <div className={s.scannerChunk} data-hit={selectedRag >= 1 || undefined}>
                  <div className={s.chunkMeta}>
                    <span>§ 3.2.1</span>
                    <span className={s.chunkScore}>[P.4]</span>
                  </div>
                  <p className={s.chunkLine}>
                    We suspect that for large values of d_k, the dot products grow large in magnitude,{' '}
                    <mark>pushing the softmax function into regions where it has extremely small gradients.</mark>{' '}
                    To counteract this effect, we scale the dot products by 1 / √d_k.
                  </p>
                </div>

                <div className={s.scannerChunk} data-hit={selectedRag === 1 || undefined}>
                  <div className={s.chunkMeta}>
                    <span>§ 3.2.2</span>
                    <span className={s.chunkScore}>[P.7]</span>
                  </div>
                  <p className={s.chunkLine}>
                    Multi-head attention allows the model to jointly attend to information from different representation subspaces.
                  </p>
                </div>
              </div>

              <div className={s.scannerFoot}>
                <span>{tr('如果用的 AI 支持看图，扫描版也能挑一页来读。')}</span>
              </div>
            </div>
          </div>
  )
}

function ConceptMap() {
  const [hoveredNode, setHoveredNode] = useState('attention')
  const nebulaNodes = conceptNodes()
  const nodeById = Object.fromEntries(nebulaNodes.map(n => [n.id, n]))
  const masteryColor = (lvl: NebulaNode['level']) => `var(--mx-m${lvl})`
  return (
          <article className={`${s.bentoCard} ${s.spotCard}`} onPointerMove={handleSpotlightMove}>
            <div className={s.bentoCardHead}>
              <span className={s.bentoIcon}><Waypoints size={16} aria-hidden /></span>
              <span className={s.bentoKicker}>{tr('知识星图 · KNOWLEDGE NEBULA')}</span>
            </div>
            <div className={s.nebulaLayout}>
              <div className={s.nebulaCopy}>
                <h3 className={s.bentoTitle}>{tr('没看懂这一页，该往前翻哪一页？')}</h3>
                <p className={s.bentoDesc}>{tr('顺着连线找出相关概念。比如没看懂注意力机制里的那一步，先回头看看点积和方差。')}</p>
                <div className={s.nebulaScale}>
                  <span className={s.miniHint}>{tr('五级掌握色阶')}</span>
                  <div className={s.masteryDots}>
                    {[1, 2, 3, 4, 5].map(i => (
                      <span key={i} className={`${s.masteryDot} ${s[`m${i}` as keyof typeof s]}`} />
                    ))}
                  </div>
                </div>
              </div>

              <div className={s.nebulaCanvas}>
                <svg viewBox="0 0 410 160" className={s.nebulaSvg} role="group" aria-label={tr('交互式知识星图示意')}>
                  {edges.map(([a, b], idx) => {
                    const na = nodeById[a]
                    const nb = nodeById[b]
                    const activeEdge = hoveredNode === a || hoveredNode === b
                    const pathD = `M ${na.x} ${na.y} L ${nb.x} ${nb.y}`
                    return (
                      <g key={`${a}-${b}`}>
                        <line
                          x1={na.x}
                          y1={na.y}
                          x2={nb.x}
                          y2={nb.y}
                          stroke={activeEdge ? 'var(--mx-evidence)' : 'var(--mx-border-strong)'}
                          strokeWidth={activeEdge ? '1.8' : '1.1'}
                          opacity={activeEdge ? '0.95' : '0.45'}
                        />
                        {activeEdge && (
                          <circle r="2.4" fill="var(--mx-live)">
                            <animateMotion dur={`${1.6 + (idx % 3) * 0.45}s`} repeatCount="indefinite" path={pathD} />
                          </circle>
                        )}
                      </g>
                    )
                  })}
                  {nebulaNodes.map((node, idx) => {
                    const isHot = hoveredNode === node.id
                    const isLinked = hoveredNode ? node.links.includes(hoveredNode) : false
                    return (
                      <g
                        key={node.id}
                        className={s.nebulaNodeGroup}
                        role="button"
                        tabIndex={0}
                        aria-label={node.label}
                        aria-pressed={isHot}
                        style={{ animationDelay: `${idx * 0.35}s` }}
                        onMouseEnter={() => setHoveredNode(node.id)}
                        onClick={() => setHoveredNode(node.id)}
                        onKeyDown={event => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            setHoveredNode(node.id)
                          }
                        }}
                      >
                        {isHot && (
                          <circle cx={node.x} cy={node.y} r={node.r + 7} fill="var(--mx-live)" opacity="0.18" />
                        )}
                        <circle
                          cx={node.x}
                          cy={node.y}
                          r={node.r}
                          fill={masteryColor(node.level)}
                          stroke={isHot ? 'var(--mx-live)' : isLinked ? 'var(--mx-evidence)' : 'var(--mx-surface)'}
                          strokeWidth={isHot ? '2.2' : '1.5'}
                        />
                        <text
                          x={node.x}
                          y={node.y + node.r + 13}
                          textAnchor="middle"
                          fill={isHot || isLinked ? 'var(--mx-text)' : 'var(--mx-text-3)'}
                          fontSize="9.5"
                          fontWeight={isHot ? '650' : '500'}
                        >
                          {node.label}
                        </text>
                      </g>
                    )
                  })}
                </svg>
              </div>
            </div>
          </article>

  )
}

function StudyTools() {
  const [flippedCards, setFlippedCards] = useState<Record<string, boolean>>({})
  const toggleFlip = (id: string) => setFlippedCards(prev => ({ ...prev, [id]: !prev[id] }))
  const flipModules = studyTools()
  return (
          <div className={s.flipGrid}>
            {flipModules.map(mod => {
              const flipped = Boolean(flippedCards[mod.id])
              return (
                <button
                  key={mod.id}
                  type="button"
                  className={s.flipScene}
                  data-flipped={flipped || undefined}
                  aria-pressed={flipped}
                  onClick={() => toggleFlip(mod.id)}
                >
                  <span className={s.flipInner}>
                    {/* Front Face */}
                    <span className={`${s.flipFace} ${s.flipFront}`}>
                      <span className={s.flipTop}>
                        <span className={s.bentoIcon}>{mod.icon}</span>
                        <span className={s.bentoKicker}>{mod.kicker}</span>
                      </span>
                      <span className={s.flipFrontTitle}>{mod.title}</span>
                      <span className={s.flipFrontSub}>{mod.frontSummary}</span>
                      <span className={s.flipHint}>
                        <RotateCw size={12} aria-hidden />
                        <span>{tr('翻过来看例子')}</span>
                      </span>
                    </span>

                    {/* Back Face */}
                    <span className={`${s.flipFace} ${s.flipBack}`}>
                      <span className={s.flipTop}>
                        <span className={s.flipBackTag}>{mod.metric}</span>
                        <span className={s.bentoKicker}>{mod.kicker}</span>
                      </span>
                      <span className={s.flipBackDesc}>{mod.backDesc}</span>
                    </span>
                  </span>
                </button>
              )
            })}
          </div>
  )
}
