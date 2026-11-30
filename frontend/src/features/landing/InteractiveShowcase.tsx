import { useState } from 'react'
import {
  BookOpen,
  Check,
  Film,
  FileText,
  RotateCcw,
  Sparkles,
} from 'lucide-react'
import { Button } from '../../ui'
import { tr, useLocaleStore } from '../../i18n'
import { handleSpotlightMove } from './useSpotlight'
import s from './landing.module.css'

export type ShowcaseActId = 'socratic' | 'evidence' | 'draft' | 'review'

const ACT_ORDER: ShowcaseActId[] = ['socratic', 'evidence', 'draft', 'review']

/**
 * Drop a rendered showcase video at `frontend/public/demo/maieutor-demo.mp4`
 * and flip this path when the animation reel is ready; the stage will surface
 * a native video view without changing page structure.
 */
const DEMO_VIDEO_URL = '/demo/maieutor-demo.mp4?v=3'
const DEMO_POSTER_URL = '/demo/maieutor-demo-poster.jpg?v=3'

interface InteractiveShowcaseProps {
  activeAct: ShowcaseActId
  onSelectAct: (act: ShowcaseActId) => void
  videoOpen?: boolean
  onVideoOpenChange?: (open: boolean) => void
}

export function InteractiveShowcase({
  activeAct,
  onSelectAct,
  videoOpen: controlledVideoOpen,
  onVideoOpenChange,
}: InteractiveShowcaseProps) {
  useLocaleStore(st => st.locale)

  const [sideThreadOpen, setSideThreadOpen] = useState(true)
  const [selectedPage, setSelectedPage] = useState<'p4' | 'p7'>('p4')
  const [draftState, setDraftState] = useState<Record<'wrong' | 'card', 'pending' | 'confirmed' | 'discarded'>>({
    wrong: 'pending',
    card: 'pending',
  })
  const [answerRevealed, setAnswerRevealed] = useState(false)
  const [masteryLevel, setMasteryLevel] = useState<number>(3)
  const [nextIntervalLabel, setNextIntervalLabel] = useState<string | null>(null)
  const [localVideoOpen, setLocalVideoOpen] = useState(false)
  const videoOpen = controlledVideoOpen ?? localVideoOpen
  const setVideoOpen = (next: boolean) => {
    setLocalVideoOpen(next)
    onVideoOpenChange?.(next)
  }

  const actIndex = ACT_ORDER.indexOf(activeAct)
  const progressPct = ((actIndex + 1) / ACT_ORDER.length) * 100

  const acts: Array<{ id: ShowcaseActId; num: string; label: string }> = [
    { id: 'socratic', num: '01', label: tr('追问与划词小窗') },
    { id: 'evidence', num: '02', label: tr('原文证据定位') },
    { id: 'draft', num: '03', label: tr('草稿确认写入') },
    { id: 'review', num: '04', label: tr('今日行动与复习') },
  ]

  const selectAct = (id: ShowcaseActId) => {
    setVideoOpen(false)
    onSelectAct(id)
  }

  return (
    <div
      className={`${s.stage} ${s.spotCard}`}
      role="region"
      aria-label={tr('启问核心学习闭环交互演示')}
      onPointerMove={handleSpotlightMove}
    >
      <div className={s.stageBar}>
        <div className={s.stageTabs} role="tablist" aria-label={tr('学习闭环演示步骤')}>
          {acts.map(act => (
            <button
              key={act.id}
              type="button"
              role="tab"
              aria-selected={!videoOpen && activeAct === act.id}
              className={s.stageTab}
              onClick={() => selectAct(act.id)}
            >
              <span className={s.stageTabNum}>{act.num}</span>
              <span>{act.label}</span>
            </button>
          ))}
        </div>

        <div className={s.stageMetaControls}>
          <button
            type="button"
            className={`${s.stagePlayBtn} ${s.stageVideoTrigger}`}
            data-playing={videoOpen || undefined}
            onClick={() => setVideoOpen(!videoOpen)}
          >
            <Film size={13} aria-hidden />
            <span>{videoOpen ? tr('返回交互体验') : tr('观看 60s 动画短片')}</span>
          </button>
        </div>
      </div>

      <div className={s.stageProgressTrack} aria-hidden="true">
        <div className={s.stageProgressFill} style={{ width: `${progressPct}%` }} />
      </div>

      <div className={s.stageCanvas}>
        <div key={videoOpen ? 'video' : activeAct} className={s.stageActBody}>
          {videoOpen ? (
            <div className={s.videoFrame}>
              <video
                src={DEMO_VIDEO_URL}
                poster={DEMO_POSTER_URL}
                controls
                autoPlay
                playsInline
                className={s.stageVideo}
              />
            </div>
          ) : activeAct === 'socratic' ? (
            <div className={s.stageSplit}>
              <div className={s.stagePane}>
                <div className={s.paneHeader}>
                  <span>{tr('主线对话 · 苏格拉底追问')}</span>
                  <span className={s.paneTag}>/socratic</span>
                </div>
                <div className={s.bubbleUser}>
                  {tr('看懂了点积注意力，但还是不理解为什么要除以 √d_k，直接做 Softmax 不行吗？')}
                </div>
                <div className={s.bubbleCoach}>
                  <span className={s.coachLabel}>
                    <Sparkles size={13} aria-hidden />
                    <span>{tr('启问教练 · 先不给结论')}</span>
                  </span>
                  <p>
                    {tr('先想一个边界情况：假设 q 和 k 的每个分量都是均值为 0、方差为 1 的独立随机变量，当维度 d_k 扩大到 512 时，它们点积的')}
                    <button
                      type="button"
                      className={`${s.inlineTermBtn} ${s.termPulse}`}
                      onClick={() => setSideThreadOpen(v => !v)}
                    >
                      {tr('方差会怎么变化')}
                    </button>
                    {tr('？这又会把 Softmax 的梯度推向哪里？')}
                    <span className={s.liveCaret} aria-hidden="true" />
                  </p>
                </div>
                <p className={s.miniHint}>
                  {tr('点击上方高亮短语，体验在不打断主线的情况下开启「临时概念追问小窗」。')}
                </p>
              </div>

              <div className={`${s.stagePane} ${s.stagePaneSunken}`}>
                <div className={s.paneHeader}>
                  <span>{tr('临时概念追问小窗')}</span>
                  <span className={s.paneTag}>{sideThreadOpen ? tr('已展开') : tr('已收起')}</span>
                </div>
                {sideThreadOpen ? (
                  <div className={s.sideThreadCard}>
                    <div className={s.sideThreadTitle}>
                      <span>{tr('划词术语：点积方差随维度增长')}</span>
                      <span className={s.sideThreadBadge}>{tr('不污染主线')}</span>
                    </div>
                    <p className={s.sideThreadBody}>
                      {tr('两个独立标准随机变量的乘积方差为 1；512 项相加后，点积方差线性膨胀到 512，标准差达到 √512 ≈ 22.6。除以 √d_k 恰好把方差拉回 1，避免 Softmax 进入梯度接近 0 的饱和区。')}
                    </p>
                    <div className={s.sideThreadFoot}>
                      <span>{tr('快模型已提炼为 1 条待确认记忆卡线索')}</span>
                      <Button size="sm" variant="ghost" onClick={() => selectAct('draft')}>
                        {tr('查看草稿 →')}
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className={s.sideThreadCard}>
                    <p className={s.sideThreadBody}>
                      {tr('小窗已收起。划词任意生僻术语即可随时唤出独立追问，主线记录始终保持清晰。')}
                    </p>
                    <div>
                      <Button size="sm" variant="secondary" onClick={() => setSideThreadOpen(true)}>
                        {tr('重新打开小窗')}
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          ) : activeAct === 'evidence' ? (
            <div className={s.stageSplit}>
              <div className={s.stagePane}>
                <div className={s.paneHeader}>
                  <span>{tr('循证回答 · 可点击页码引用')}</span>
                  <span className={s.paneTag}>/deepread</span>
                </div>
                <div className={s.bubbleCoach}>
                  <span className={s.coachLabel}>
                    <BookOpen size={13} aria-hidden />
                    <span>{tr('基于已导入 PDF 资料')}</span>
                  </span>
                  <p>
                    {tr('作者在缩放点积注意力一节明确指出：当 d_k 较大时，点积量级过大，会把 Softmax 推入梯度极小的区域，因此引入 1/√d_k 缩放因子')}
                    <button
                      type="button"
                      className={s.citeBtn}
                      aria-pressed={selectedPage === 'p4'}
                      onClick={() => setSelectedPage('p4')}
                    >
                      [P.4]
                    </button>
                    {tr('；而在多头注意力中，每个头被投影到更低维度 d_k = d_model / h，使总计算成本与单头相近')}
                    <button
                      type="button"
                      className={s.citeBtn}
                      aria-pressed={selectedPage === 'p7'}
                      onClick={() => setSelectedPage('p7')}
                    >
                      [P.7]
                    </button>
                    {tr('。')}
                  </p>
                </div>
                <p className={s.miniHint}>
                  {tr('点击 [P.4] 或 [P.7]，右侧原文分栏将直接跳转到对应页并高亮依据段落。')}
                </p>
              </div>

              <div className={`${s.stagePane} ${s.stagePaneSunken}`}>
                <div className={s.paneHeader}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.35rem' }}>
                    <FileText size={13} aria-hidden />
                    <span>Attention_Is_All_You_Need.pdf</span>
                  </span>
                  <span className={s.paneTag}>{selectedPage === 'p4' ? 'Page 4 / 15' : 'Page 7 / 15'}</span>
                </div>
                <article key={selectedPage} className={`${s.pdfSheet} ${s.pdfPageFlip}`}>
                  <div className={s.pdfMeta}>
                    <span>{selectedPage === 'p4' ? 'Section 3.2.1' : 'Section 3.2.2'}</span>
                    <span>{selectedPage === 'p4' ? '[P.4]' : '[P.7]'}</span>
                  </div>
                  <h4 className={s.pdfHeading}>
                    {selectedPage === 'p4' ? 'Scaled Dot-Product Attention' : 'Multi-Head Attention'}
                  </h4>
                  <p className={s.pdfParagraph}>
                    {selectedPage === 'p4' ? (
                      <>
                        We suspect that for large values of d_k, the dot products grow large in magnitude,{' '}
                        <mark>pushing the softmax function into regions where it has extremely small gradients.</mark>{' '}
                        To counteract this effect, we scale the dot products by 1 / √d_k.
                      </>
                    ) : (
                      <>
                        Due to the reduced dimension of each head,{' '}
                        <mark>the total computational cost is similar to that of single-head attention with full dimensionality.</mark>{' '}
                        Multi-head attention allows the model to jointly attend to information from different representation subspaces.
                      </>
                    )}
                  </p>
                </article>
              </div>
            </div>
          ) : activeAct === 'draft' ? (
            <div className={s.draftGrid}>
              <div className={s.draftCard} data-status={draftState.wrong}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.6rem' }}>
                  <div className={s.draftTop}>
                    <span className={s.draftKind}>{tr('错题与盲点草稿')}</span>
                    <span
                      className={`${s.statusPill} ${
                        draftState.wrong === 'confirmed'
                          ? s.statusConfirmed
                          : draftState.wrong === 'discarded'
                            ? s.statusDiscarded
                            : s.statusPending
                      }`}
                    >
                      {draftState.wrong === 'confirmed'
                        ? tr('已确认写入')
                        : draftState.wrong === 'discarded'
                          ? tr('已撤回')
                          : tr('待你确认')}
                    </span>
                  </div>
                  <div className={s.draftTitle}>{tr('混淆 Softmax 数值溢出与梯度消失原因')}</div>
                  <p className={s.draftBody}>
                    {tr('依据：刚才对话与 [P.4] 原文。缩放因子 1/√d_k 主要为了抑制高维点积导致的 Softmax 饱和与梯度极小，而非单纯归一化输出范围。')}
                  </p>
                </div>
                <div className={s.draftActions}>
                  {draftState.wrong === 'pending' ? (
                    <>
                      <Button
                        size="sm"
                        variant="primary"
                        icon={<Check size={14} />}
                        onClick={() => setDraftState(prev => ({ ...prev, wrong: 'confirmed' }))}
                      >
                        {tr('确认写入')}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setDraftState(prev => ({ ...prev, wrong: 'discarded' }))}
                      >
                        {tr('暂不保存')}
                      </Button>
                    </>
                  ) : (
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<RotateCcw size={13} />}
                      onClick={() => setDraftState(prev => ({ ...prev, wrong: 'pending' }))}
                    >
                      {tr('重置状态')}
                    </Button>
                  )}
                </div>
              </div>

              <div className={s.draftCard} data-status={draftState.card}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.6rem' }}>
                  <div className={s.draftTop}>
                    <span className={s.draftKind}>{tr('FSRS 记忆卡草稿')}</span>
                    <span
                      className={`${s.statusPill} ${
                        draftState.card === 'confirmed'
                          ? s.statusConfirmed
                          : draftState.card === 'discarded'
                            ? s.statusDiscarded
                            : s.statusPending
                      }`}
                    >
                      {draftState.card === 'confirmed'
                        ? tr('已加入复习队列')
                        : draftState.card === 'discarded'
                          ? tr('已撤回')
                          : tr('待你确认')}
                    </span>
                  </div>
                  <div className={s.draftTitle}>{tr('问：为什么点积注意力要除以 √d_k，而不是 d_k？')}</div>
                  <p className={s.draftBody}>
                    {tr('答：独立分量点积的方差与 d_k 成正比，标准差与 √d_k 成正比。除以 √d_k 才能使缩放后方差稳定在 1；除以 d_k 会过度压缩方差。')}
                  </p>
                </div>
                <div className={s.draftActions}>
                  {draftState.card === 'pending' ? (
                    <>
                      <Button
                        size="sm"
                        variant="primary"
                        icon={<Check size={14} />}
                        onClick={() => setDraftState(prev => ({ ...prev, card: 'confirmed' }))}
                      >
                        {tr('确认制卡')}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setDraftState(prev => ({ ...prev, card: 'discarded' }))}
                      >
                        {tr('暂不保存')}
                      </Button>
                    </>
                  ) : (
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<RotateCcw size={13} />}
                      onClick={() => setDraftState(prev => ({ ...prev, card: 'pending' }))}
                    >
                      {tr('重置状态')}
                    </Button>
                  )}
                </div>
              </div>
            </div>
          ) : (
            <div className={s.stageSplit}>
              <div className={s.stagePane}>
                <div className={s.paneHeader}>
                  <span>{tr('今日 · 先做最值得的一件事')}</span>
                  <span className={s.paneTag}>{tr('到期复习 1 项')}</span>
                </div>
                <div className={s.focusHero}>
                  <span className={s.focusKicker}>{tr('今日推荐下一步')}</span>
                  <h4 className={s.focusGoal}>{tr('独立复述：缩放点积注意力的方差推导')}</h4>
                  <p className={s.miniHint}>
                    {tr('来自你 3 天前的划词盲点与 [P.4] 原文批注，预计 5 分钟完成一次延迟主动回忆。')}
                  </p>
                </div>
                <div className={s.masteryRow}>
                  <span className={s.miniHint}>{tr('当前概念掌握度')}</span>
                  <div className={s.masteryDots} aria-label={`Mastery ${masteryLevel}/5`}>
                    {[1, 2, 3, 4, 5].map(level => (
                      <span
                        key={level}
                        className={`${s.masteryDot} ${
                          level === 1
                            ? s.m1
                            : level === 2
                              ? s.m2
                              : level === 3
                                ? s.m3
                                : level === 4
                                  ? s.m4
                                  : s.m5
                        } ${level > masteryLevel ? s.masteryDotDim : ''}`}
                      />
                    ))}
                  </div>
                </div>
              </div>

              <div className={`${s.stagePane} ${s.stagePaneSunken}`}>
                <div className={s.paneHeader}>
                  <span>{tr('FSRS 主动回忆卡')}</span>
                  <span className={s.paneTag}>
                    {nextIntervalLabel ? nextIntervalLabel : tr('等待作答')}
                  </span>
                </div>
                <div className={s.recallCard}>
                  <p className={s.recallPrompt}>
                    {tr('不看公式，请用自己的话解释：为什么高维点积会让 Softmax 难以训练？')}
                  </p>
                  {answerRevealed ? (
                    <>
                      <div className={s.recallAnswer}>
                        {tr('维度越高，点积结果的离散程度按 √d_k 放大，Softmax 输出会迅速趋近 one-hot，导致大部分位置梯度接近 0。')}
                      </div>
                      <div className={s.recallRatings}>
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            setMasteryLevel(3)
                            setNextIntervalLabel(tr('已排期：2 天后复测'))
                          }}
                        >
                          {tr('还有些模糊 · 2 天')}
                        </Button>
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={() => {
                            setMasteryLevel(5)
                            setNextIntervalLabel(tr('已排期：11 天后复测'))
                          }}
                        >
                          {tr('清楚掌握 · 11 天')}
                        </Button>
                      </div>
                    </>
                  ) : (
                    <div>
                      <Button size="sm" variant="primary" onClick={() => setAnswerRevealed(true)}>
                        {tr('我已试着复述，核对要点')}
                      </Button>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      <div className={s.stageFooter}>
        <span className={s.videoPlaceholderNote}>
          <Film size={13} aria-hidden />
          <span>{tr('60 秒 1080p 功能概念短片已上线，点击右上角可随时切换观看。')}</span>
        </span>
        <a href={DEMO_VIDEO_URL} target="_blank" rel="noopener noreferrer" className={s.videoDirectLink}>
          {tr('新窗口打开高清原片 (MP4) ↗')}
        </a>
      </div>
    </div>
  )
}
