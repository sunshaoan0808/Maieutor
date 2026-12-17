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

const DEMO_VIDEO_URL = '/demo/maieutor-demo.mp4?v=4'
const DEMO_POSTER_URL = '/demo/maieutor-demo-poster.jpg?v=4'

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
  const [draftState, setDraftState] = useState<Record<'note' | 'card', 'pending' | 'confirmed' | 'discarded'>>({
    note: 'pending',
    card: 'pending',
  })
  const [answerRevealed, setAnswerRevealed] = useState(false)
  const [intervalDays, setIntervalDays] = useState<2 | 11 | null>(null)
  const nextIntervalLabel = intervalDays === 2 ? tr('示例：2 天后复习') : intervalDays === 11 ? tr('示例：11 天后复习') : null
  const [localVideoOpen, setLocalVideoOpen] = useState(false)
  const videoOpen = controlledVideoOpen ?? localVideoOpen
  const setVideoOpen = (next: boolean) => {
    setLocalVideoOpen(next)
    onVideoOpenChange?.(next)
  }

  const actIndex = ACT_ORDER.indexOf(activeAct)
  const progressPct = ((actIndex + 1) / ACT_ORDER.length) * 100

  const acts: Array<{ id: ShowcaseActId; num: string; label: string }> = [
    { id: 'socratic', num: '01', label: tr('划词追问') },
    { id: 'evidence', num: '02', label: tr('对照原文') },
    { id: 'draft', num: '03', label: tr('留下笔记') },
    { id: 'review', num: '04', label: tr('过几天再练') },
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
            <span>{videoOpen ? tr('返回交互体验') : tr('看 90 秒短片')}</span>
          </button>
        </div>
      </div>

      <div className={s.stageProgressTrack} aria-hidden="true">
        <div className={s.stageProgressFill} style={{ width: `${progressPct}%` }} />
      </div>

      <div className={s.stageCanvas} data-video={videoOpen || undefined}>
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
                  <span>{tr('正在读 · 注意力机制')}</span>
                </div>
                <div className={s.bubbleUser}>
                  {tr('论文里这一步，为什么要除以一个平方根？')}
                </div>
                <div className={s.bubbleCoach}>
                  <span className={s.coachLabel}>
                    <Sparkles size={13} aria-hidden />
                    <span>{tr('启问教练')}</span>
                  </span>
                  <p>
                    {tr('为了不让分数忽高忽低。想想看，如果把 512 个相互独立、方差都是 1 的随机变量加起来，')}
                    <button
                      type="button"
                      className={`${s.inlineTermBtn} ${s.termPulse}`}
                      onClick={() => setSideThreadOpen(v => !v)}
                    >
                      {tr('方差会怎么变化')}
                    </button>
                    {tr('？')}
                    <span className={s.liveCaret} aria-hidden="true" />
                  </p>
                </div>
                <p className={s.miniHint}>
                  {tr('点一下高亮的词。问完这句，回来接着读。')}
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
                      <span>{tr('「方差」是什么？')}</span>
                      <span className={s.sideThreadBadge}>{tr('临时追问')}</span>
                    </div>
                    <p className={s.sideThreadBody}>
                      {tr('方差衡量一组数有多分散。两班平均分都是 80 分，一班人人 80，另一班一半 60、一半 100。第二班的方差就更大。')}
                    </p>
                    <div className={s.sideThreadFoot}>
                      <span>{tr('想把刚才的解释留下来？')}</span>
                      <Button size="sm" variant="ghost" onClick={() => selectAct('draft')}>
                        {tr('查看草稿 →')}
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className={s.sideThreadCard}>
                    <p className={s.sideThreadBody}>
                      {tr('小窗已收起。刚才读到的那一句还在。')}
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
                  <span>{tr('点页码，核对作者的原话')}</span>
                </div>
                <div className={s.bubbleCoach}>
                  <span className={s.coachLabel}>
                    <BookOpen size={13} aria-hidden />
                    <span>{tr('基于已导入 PDF 资料')}</span>
                  </span>
                  <p>
                    {tr('作者担心点积太大，让模型难以继续学习，所以先把分数缩小')}
                    <button
                      type="button"
                      className={s.citeBtn}
                      aria-pressed={selectedPage === 'p4'}
                      onClick={() => setSelectedPage('p4')}
                    >
                      [P.4]
                    </button>
                    {tr('。后面还解释了为什么用多个头，计算量仍然可以和单个头差不多')}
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
                  {tr('试试两个页码，看看每一句的出处。')}
                </p>
              </div>

              <div className={`${s.stagePane} ${s.stagePaneSunken}`}>
                <div className={s.paneHeader}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.35rem' }}>
                    <FileText size={13} aria-hidden />
                    <span>{tr('注意力机制 · 示例讲义')}</span>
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
              <div className={s.draftCard} data-status={draftState.note}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.6rem' }}>
                  <div className={s.draftTop}>
                    <span className={s.draftKind}>{tr('按你的要求起草笔记')}</span>
                    <span
                      className={`${s.statusPill} ${
                        draftState.note === 'confirmed'
                          ? s.statusConfirmed
                          : draftState.note === 'discarded'
                            ? s.statusDiscarded
                            : s.statusPending
                      }`}
                    >
                      {draftState.note === 'confirmed'
                        ? tr('已确认写入')
                        : draftState.note === 'discarded'
                          ? tr('未保存')
                          : tr('待你确认')}
                    </span>
                  </div>
                  <div className={s.draftTitle}>{tr('为什么要缩小分数？')}</div>
                  <p className={s.draftBody}>
                    {tr('对照第 4 页：分数差得太远，模型容易把注意力几乎全给一个位置，很难再调回来。')}
                  </p>
                </div>
                <div className={s.draftActions}>
                  {draftState.note === 'pending' ? (
                    <>
                      <Button
                        size="sm"
                        variant="primary"
                        icon={<Check size={14} />}
                        onClick={() => setDraftState(prev => ({ ...prev, note: 'confirmed' }))}
                      >
                        {tr('确认写入')}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setDraftState(prev => ({ ...prev, note: 'discarded' }))}
                      >
                        {tr('暂不保存')}
                      </Button>
                    </>
                  ) : (
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<RotateCcw size={13} />}
                      onClick={() => setDraftState(prev => ({ ...prev, note: 'pending' }))}
                    >
                      {tr('重置状态')}
                    </Button>
                  )}
                </div>
              </div>

              <div className={s.draftCard} data-status={draftState.card}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.6rem' }}>
                  <div className={s.draftTop}>
                  <span className={s.draftKind}>{tr('记忆卡草稿')}</span>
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
                          ? tr('未保存')
                          : tr('待你确认')}
                    </span>
                  </div>
                  <div className={s.draftTitle}>{tr('那 512 个数加起来，要除以多少？')}</div>
                  <p className={s.draftBody}>
                    {tr('每一项方差为 1，彼此独立，和的方差就是 512。要把它还原到 1，得除以 √512。')}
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
                  <h4 className={s.focusGoal}>{tr('合上书，讲讲那个平方根')}</h4>
                  <p className={s.miniHint}>
                    {tr('还记得第 4 页吗？上次你在这里停下来，问了「方差」的意思。')}
                  </p>
                </div>
                <div className={s.masteryRow}>
                  <span className={s.miniHint}>{tr('回忆自评示例 · 不计入独立复测')}</span>
                  <div className={s.masteryDots} aria-hidden="true">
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
                        } ${level > (intervalDays === 11 ? 5 : intervalDays === 2 ? 3 : 0) ? s.masteryDotDim : ''}`}
                      />
                    ))}
                  </div>
                </div>
              </div>

              <div className={`${s.stagePane} ${s.stagePaneSunken}`}>
                <div className={s.paneHeader}>
                  <span>{tr('记忆卡')}</span>
                  <span className={s.paneTag}>
                    {nextIntervalLabel ? nextIntervalLabel : tr('等待作答')}
                  </span>
                </div>
                <div className={s.recallCard}>
                  <p className={s.recallPrompt}>
                    {tr('这次换成 100 项，每项方差是 1，彼此独立。总和该除以几，才能让方差回到 1？')}
                  </p>
                  {answerRevealed ? (
                    <>
                      <div className={s.recallAnswer}>
                        {tr('除以 10。总和的方差是 100，数值除以 10，方差就要除以 10 的平方。')}
                      </div>
                      <div className={s.recallRatings}>
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => setIntervalDays(2)}
                        >
                          {tr('还有些模糊 · 2 天')}
                        </Button>
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={() => setIntervalDays(11)}
                        >
                          {tr('记得很清楚 · 11 天')}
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
          <span>{tr('90 秒演示短片 · 中文')}</span>
        </span>
        <a href={DEMO_VIDEO_URL} target="_blank" rel="noopener noreferrer" className={s.videoDirectLink}>
          {tr('新窗口打开高清原片 (MP4) ↗')}
        </a>
      </div>
    </div>
  )
}
