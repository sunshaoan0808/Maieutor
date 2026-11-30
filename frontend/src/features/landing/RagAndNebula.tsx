import { useState } from 'react'
import {
  BookOpen,
  Brain,
  Check,
  Compass,
  Database,
  FileSearch,
  Layers,
  RotateCw,
  Route,
  Sparkles,
  Waypoints,
  X,
} from 'lucide-react'
import { tr, useLocaleStore } from '../../i18n'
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

export function RagAndNebula() {
  useLocaleStore(st => st.locale)
  const [hoveredNode, setHoveredNode] = useState<string>('attention')
  const [selectedRag, setSelectedRag] = useState<number>(2)
  const [flippedCards, setFlippedCards] = useState<Record<string, boolean>>({})

  const toggleFlip = (id: string) => {
    setFlippedCards(prev => ({ ...prev, [id]: !prev[id] }))
  }

  const nebulaNodes: NebulaNode[] = [
    { id: 'linear', x: 54, y: 42, r: 9, level: 5, label: tr('矩阵点积'), links: ['variance', 'attention'] },
    { id: 'variance', x: 152, y: 28, r: 10, level: 4, label: tr('方差缩放'), links: ['linear', 'attention', 'softmax'] },
    { id: 'attention', x: 162, y: 98, r: 13, level: 4, label: tr('缩放点积注意力'), links: ['linear', 'variance', 'softmax', 'multihead'] },
    { id: 'softmax', x: 266, y: 44, r: 10, level: 3, label: tr('Softmax 饱和'), links: ['variance', 'attention', 'grad'] },
    { id: 'multihead', x: 274, y: 120, r: 11, level: 2, label: tr('多头注意力'), links: ['attention', 'grad'] },
    { id: 'grad', x: 356, y: 80, r: 9, level: 2, label: tr('梯度稳定性'), links: ['softmax', 'multihead'] },
  ]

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

  const nodeById = Object.fromEntries(nebulaNodes.map(n => [n.id, n]))
  const masteryColor = (lvl: NebulaNode['level']) => `var(--mx-m${lvl})`

  const ragSteps = [
    {
      num: '01',
      icon: <Database size={16} aria-hidden />,
      title: tr('多源资料汇入'),
      desc: tr('PDF / Word / PPT / EPUB / Markdown / 文件夹 / ZIP 与网页安全剪藏'),
      badge: 'INGEST · 7 FORMATS',
    },
    {
      num: '02',
      icon: <Layers size={16} aria-hidden />,
      title: tr('页码锚定切片'),
      desc: tr('解析章节结构并保留精确页码坐标，建立稀疏词法与语义向量双索引'),
      badge: 'CHUNK · PAGE ANCHOR',
    },
    {
      num: '03',
      icon: <FileSearch size={16} aria-hidden />,
      title: tr('混合检索 + 重排'),
      desc: tr('BM25/pg_trgm 稀疏预筛 + 向量召回 + Rerank 精排，优先命中你的原书'),
      badge: 'SCORE 0.94 · RERANK',
    },
    {
      num: '04',
      icon: <BookOpen size={16} aria-hidden />,
      title: tr('[P.N] 直跳精读'),
      desc: tr('回答附带可点击暖琥珀页码，点开即在右侧 PDF 分栏定位高亮原段'),
      badge: 'JUMP · [P.4] VERIFIED',
    },
  ]

  const flipModules = [
    {
      id: 'roadmap',
      icon: <Route size={18} aria-hidden />,
      kicker: tr('学习路线画布'),
      title: tr('先协商路线，实测通关一节才点亮一节'),
      frontSummary: tr('阶段目标 · 先修依赖 · 独立实测点亮主脉'),
      backDesc: tr('用 /roadmap 规划阶段目标、先修顺序与验收标准。不是勾完待办就假装学会，每通过一次独立自测，路径主脉才向前点亮一段。'),
      metric: tr('实测通关机制'),
    },
    {
      id: 'today',
      icon: <Compass size={18} aria-hidden />,
      kicker: tr('今日单点聚焦'),
      title: tr('每天只给最值得做的一件事'),
      frontSummary: tr('到期复习 · 上次断点 · 一键缩到 1 分钟起步'),
      backDesc: tr('综合到期复习、上次断点与薄弱环节自动排定今日优先级。状态不佳、拖延卡壳时，支持一键「缩到 1 分钟起步」温和启动。'),
      metric: tr('低摩擦启动'),
    },
    {
      id: 'memory',
      icon: <Brain size={18} aria-hidden />,
      kicker: tr('长期学习记忆 & 洞察'),
      title: tr('越用越懂你的学习画像，且变动透明可控'),
      frontSummary: tr('高效时段 · 顺手块长 · 冲突变动由你拍板'),
      backDesc: tr('自动沉淀你的高效时段、专注块长与易错规律，输出周报/月报微调建议；涉及长期方向调整或新旧冲突时，必须交由你拍板确认。'),
      metric: tr('透明可控画像'),
    },
    {
      id: 'skills',
      icon: <Sparkles size={18} aria-hidden />,
      kicker: tr('10+ 内置学习 Skill'),
      title: tr('像装工具一样扩展你的学习方法'),
      frontSummary: tr('内置 10 项方法 · 拖拽 .md / .json 自定义导入'),
      backDesc: tr('开箱自带 /socratic · /feynman · /deepread · /mindmap · /diagram · /compare · /quiz · /roadmap 等方法，并支持拖拽本地 .md / .json 自定义导入。'),
      metric: tr('可插拔教学法'),
    },
  ]

  const compareRows = [
    {
      dim: tr('提问与引导方式'),
      generic: tr('一秒吐出完整标准答案，看完容易产生“我懂了”的错觉'),
      maieutor: tr('苏格拉底追问 + 费曼复述 + 划词小窗，逼出自主推导与表达'),
    },
    {
      dim: tr('资料与事实依据'),
      generic: tr('容易脱离教材泛泛而谈，甚至编造页码或概念细节'),
      maieutor: tr('私有混合 RAG 知识库 + [P.N] 页码引用，点开直跳右侧 PDF 原件'),
    },
    {
      dim: tr('笔记、错题与记忆'),
      generic: tr('聊完就沉底在历史列表里，下次提问仍要从头再讲背景'),
      maieutor: tr('自动起草错题、笔记、FSRS 记忆卡与长期画像，经你确认后入库'),
    },
    {
      dim: tr('长期留存与节奏'),
      generic: tr('没有复习排程与专注闭环，很难知道今天该推进哪一步'),
      maieutor: tr('今日单点聚焦 + 墨砚番茄钟 + FSRS 间隔复习 + 延迟独立复测'),
    },
  ]

  return (
    <>
      {/* Section 03: Vertical Energy-Rail RAG + Laser-Scanning Document Glass */}
      <section className={s.section} id="rag" data-reveal="true">
        <div className={s.container}>
          <div className={s.sectionHead}>
            <span className={s.sectionIndex}>03 · EVIDENCE-LED RAG</span>
            <h2 className={s.sectionTitle}>{tr('私有 RAG 知识库，句句都能跳回原书那一页')}</h2>
            <p className={s.sectionLead}>
              {tr('不是把文件简单塞进上下文窗口，而是围绕“可追溯精读”设计的混合检索管线：导入后即可在对话、复习与路线图里持续复用。')}
            </p>
          </div>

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
                <span className={s.scannerDocName}>Attention_Is_All_You_Need.pdf</span>
                <span className={s.scannerBadge}>{ragSteps[selectedRag].badge}</span>
              </div>

              <div className={s.scannerChunks}>
                <div className={s.scannerChunk} data-hit={selectedRag === 0 || undefined}>
                  <div className={s.chunkMeta}>
                    <span>CHUNK #11 · Section 3.1</span>
                    <span>[P.3]</span>
                  </div>
                  <p className={s.chunkLine}>
                    Encoder and Decoder Stacks — N = 6 identical layers with residual connections and layer normalization.
                  </p>
                </div>

                <div className={s.scannerChunk} data-hit={selectedRag >= 1 || undefined}>
                  <div className={s.chunkMeta}>
                    <span>CHUNK #14 · Section 3.2.1</span>
                    <span className={s.chunkScore}>Score 0.94 · [P.4]</span>
                  </div>
                  <p className={s.chunkLine}>
                    We suspect that for large values of d_k, the dot products grow large in magnitude,{' '}
                    <mark>pushing the softmax function into regions where it has extremely small gradients.</mark>{' '}
                    To counteract this effect, we scale the dot products by 1 / √d_k.
                  </p>
                </div>

                <div className={s.scannerChunk} data-hit={selectedRag === 3 || undefined}>
                  <div className={s.chunkMeta}>
                    <span>CHUNK #18 · Section 3.2.2</span>
                    <span className={s.chunkScore}>Score 0.87 · [P.7]</span>
                  </div>
                  <p className={s.chunkLine}>
                    Multi-head attention allows the model to jointly attend to information from different representation subspaces.
                  </p>
                </div>
              </div>

              <div className={s.scannerFoot}>
                <span>{tr('资料掌握谱热力书架')} · {tr('先草稿，再落库')} · {tr('项目级资料隔离')}</span>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Section 04: Knowledge Nebula + 3D Flip Feature Cards */}
      <section className={s.section} id="systems" data-reveal="true">
        <div className={s.container}>
          <div className={s.sectionHead}>
            <span className={s.sectionIndex}>04 · COMPLETE STUDY COCKPIT</span>
            <h2 className={s.sectionTitle}>{tr('不止于聊天，一整套互相咬合的学习系统')}</h2>
            <p className={s.sectionLead}>
              {tr('从知识星图、学习路线、番茄专注到错题本与长期记忆，所有模块共享同一套证据底座；悬停或点击下方卡片翻转查看系统设计。')}
            </p>
          </div>

          {/* Full-width Knowledge Nebula Card */}
          <article className={`${s.bentoCard} ${s.bentoWide} ${s.spotCard}`} style={{ marginBottom: '1.15rem' }} onPointerMove={handleSpotlightMove}>
            <div className={s.bentoCardHead}>
              <span className={s.bentoIcon}><Waypoints size={16} aria-hidden /></span>
              <span className={s.bentoKicker}>{tr('知识星图 · KNOWLEDGE NEBULA')}</span>
            </div>
            <div className={s.nebulaLayout}>
              <div className={s.nebulaCopy}>
                <h3 className={s.bentoTitle}>{tr('把零散概念织成网，一眼揪出卡住你的先修短板')}</h3>
                <p className={s.bentoDesc}>
                  {tr('力导向知识图谱实时呈现概念间的先修与跨领域关联，用五级鼠尾草绿直观标明实测掌握度。悬停右侧节点查看关联路径。')}
                </p>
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
                <svg viewBox="0 0 410 160" className={s.nebulaSvg} role="img" aria-label={tr('交互式知识星图示意')}>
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
                        style={{ animationDelay: `${idx * 0.35}s` }}
                        onMouseEnter={() => setHoveredNode(node.id)}
                        onClick={() => setHoveredNode(node.id)}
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

          {/* 4 Interactive 3D Flip Cards */}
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
                        <span>{tr('悬停或点击翻转查看设计')}</span>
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
        </div>
      </section>

      {/* Section 05: Dramatic Split Contrast Stage */}
      <section className={s.section} id="compare" data-reveal="true">
        <div className={s.container}>
          <div className={s.sectionHead}>
            <span className={s.sectionIndex}>05 · DIFFERENCE</span>
            <h2 className={s.sectionTitle}>{tr('为什么不是又一个 AI 聊天框')}</h2>
            <p className={s.sectionLead}>
              {tr('通用对话擅长替你完成输出，启问专注帮你把知识真正装进大脑。')}
            </p>
          </div>

          <div className={s.vsStage} role="table" aria-label={tr('启问与通用 AI 对话工具对比')}>
            <div className={s.vsColumnMuted}>
              <div className={s.vsHeaderMuted}>{tr('通用 AI 对话框')}</div>
              {compareRows.map(row => (
                <div key={row.dim} className={s.vsItemMuted}>
                  <span className={s.vsDim}>{row.dim}</span>
                  <div className={s.vsLine}>
                    <X size={14} className={s.iconMuted} aria-hidden />
                    <span>{row.generic}</span>
                  </div>
                </div>
              ))}
            </div>

            <div className={s.vsBadgeWrap} aria-hidden="true">
              <span className={s.vsBadge}>VS</span>
            </div>

            <div className={`${s.vsColumnGlow} ${s.spotCard}`} onPointerMove={handleSpotlightMove}>
              <div className={s.vsHeaderGlow}>{tr('启问 Maieutor')}</div>
              {compareRows.map(row => (
                <div key={row.dim} className={s.vsItemGlow}>
                  <span className={s.vsDim}>{row.dim}</span>
                  <div className={s.vsLine}>
                    <Check size={14} className={s.iconGood} aria-hidden />
                    <span>{row.maieutor}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>
    </>
  )
}
