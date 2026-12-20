import { useState } from 'react'
import { BookMarked, CheckCircle2, Dna, Download, Eye, Layers, Sparkles } from 'lucide-react'
import { tr, useLocaleStore } from '../../i18n'
import { TourSection } from './TourSection'
import c from './distillationShowcase.module.css'

type DistillationTab = 'material' | 'dna'

export function DistillationShowcase() {
  useLocaleStore(st => st.locale)
  const [tab, setTab] = useState<DistillationTab>('material')
  const [showSkill, setShowSkill] = useState(false)

  const linkedModules = [
    tr('主教练按需查阅'),
    tr('后台静默备课'),
    tr('夜间笔记诊断'),
    tr('学习路线先修排序'),
    tr('错题与 Anki 打标'),
    tr('48h 独立复测防泄题'),
  ]

  const skillMarkdown = [
    tr('# 生产级 AI Agent 架构与评测实战 · 认知骨架'),
    tr('## 核心心智模型'),
    tr('- 上下文不是免费硬盘，而是带衰减曲线的注意力预算。'),
    tr('- 工具调用返回成功 ≠ 业务目标达成，必须基于结果闭环校验。'),
    tr('## 高频易混边界'),
    tr('- 滑动窗口截断（按长度丢弃）≠ 语义压缩（按证据保留）。'),
    tr('## 概念先修链'),
    tr('- 注意力预算 → 上下文分层 → 工具契约 → 评测回放'),
  ].join('\n')

  return (
    <TourSection
      id="distillation"
      icon={Sparkles}
      label={tr('全链路静默蒸馏')}
      title={tr('把厚书蒸成认知骨架，把你蒸成专属学习 DNA。')}
      summary={tr('导入教材后，优先蒸馏当前章、后台静默蒸全书与跨篇文件夹；对话、错题与卡点则沉淀成可查看、可手工编辑的「我的学习 DNA」，并支持一键导出标准 SKILL.md。')}
    >
      <div className={c.shell}>
        <div className={c.topBar}>
          <div className={c.segmented} role="tablist" aria-label={tr('蒸馏视角切换')}>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'material'}
              className={c.segBtn}
              onClick={() => setTab('material')}
            >
              <BookMarked size={15} aria-hidden />
              <span>{tr('教材与文件夹认知骨架')}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'dna'}
              className={c.segBtn}
              onClick={() => setTab('dna')}
            >
              <Dna size={15} aria-hidden />
              <span>{tr('我的学习 DNA')}</span>
            </button>
          </div>
          <span className={c.metaPill}>
            <CheckCircle2 size={13} aria-hidden />
            <span>{tr('后台静默完成 · 随时可查可改')}</span>
          </span>
        </div>

        {tab === 'material' ? (
          <div className={c.grid} role="tabpanel" aria-label={tr('教材与文件夹认知骨架')}>
            <div className={c.panel}>
              <div className={c.panelHead}>
                <h3 className={c.panelTitle}>
                  <Layers size={16} aria-hidden />
                  <span>{tr('随学随蒸 · 双进度可见')}</span>
                </h3>
                <span className={c.chip}>{tr('支持单篇与文件夹跨篇')}</span>
              </div>

              <div className={c.progressGroup}>
                <div className={c.progressRow}>
                  <div className={c.progressLabel}>
                    <span>{tr('整书认知骨架 · 生产级 AI Agent 架构与评测实战')}</span>
                    <strong>6 / 6 · 100%</strong>
                  </div>
                  <div className={c.track} aria-hidden="true">
                    <div className={c.fillBook} />
                  </div>
                </div>
                <div className={c.progressRow}>
                  <div className={c.progressLabel}>
                    <span>{tr('当前聚焦 · 第 2 章 上下文工程')}</span>
                    <strong>{tr('本章细粒度骨架就绪')}</strong>
                  </div>
                  <div className={c.track} aria-hidden="true">
                    <div className={c.fillChapter} />
                  </div>
                </div>
              </div>

              <p className={c.noteText}>
                {tr('点开想学的那一章，系统先蒸这一章的心智模型与易混边界，其余章节在后台空闲时逐章并拢成全书依赖链；导入试卷还会自动提炼题眼与陷阱。')}
              </p>

              <div className={c.chipRow} aria-label={tr('全系统联动模块')}>
                {linkedModules.map(item => (
                  <span key={item} className={c.chip}>{item}</span>
                ))}
              </div>
            </div>

            <div className={c.panel}>
              <div className={c.panelHead}>
                <h3 className={c.panelTitle}>
                  <Eye size={16} aria-hidden />
                  <span>{showSkill ? tr('导出预览 · SKILL.md') : tr('已蒸馏认知骨架（教练按需查阅）')}</span>
                </h3>
                <button
                  type="button"
                  className={c.actionBtn}
                  onClick={() => setShowSkill(prev => !prev)}
                >
                  <Download size={13} aria-hidden />
                  <span>{showSkill ? tr('返回骨架卡片') : tr('预览 SKILL.md 导出')}</span>
                </button>
              </div>

              {showSkill ? (
                <>
                  <pre className={c.skillPreview}>{skillMarkdown}</pre>
                  <p className={c.noteText}>
                    {tr('单章、整书或整个文件夹都支持一键导出为标准 SKILL.md，可直接带去 Claude / ChatGPT / Cursor / Obsidian 复用。')}
                  </p>
                </>
              ) : (
                <div className={c.skeletonList}>
                  <div className={c.skeletonItem}>
                    <span className={c.skeletonTag}>{tr('核心心智模型')}</span>
                    <p>{tr('上下文不是免费硬盘，而是带衰减曲线的注意力预算——塞得越满，关键指令越容易被稀释。')}</p>
                  </div>
                  <div className={c.skeletonItem}>
                    <span className={c.skeletonTag}>{tr('易混概念边界')}</span>
                    <p>{tr('滑动窗口截断只是按长度丢弃；真正有效的上下文压缩必须按学习证据与依赖关系保留。')}</p>
                  </div>
                  <div className={c.skeletonItem}>
                    <span className={c.skeletonTag}>{tr('工具渐进式披露')}</span>
                    <p>{tr('不把整本书硬塞进提示词：教练只看到 1 行索引提示，需要时主动调用 read_distilled_knowledge 按需查阅。')}</p>
                  </div>
                </div>
              )}
            </div>
          </div>
        ) : (
          <div className={c.grid} role="tabpanel" aria-label={tr('我的学习 DNA')}>
            <div className={c.panel}>
              <div className={c.panelHead}>
                <h3 className={c.panelTitle}>
                  <Dna size={16} aria-hidden />
                  <span>{tr('越学越懂你的个人学习档案')}</span>
                </h3>
                <span className={c.chip}>{tr('可查看 · 可编辑 · 可恢复')}</span>
              </div>

              <div className={c.skeletonList}>
                <div className={c.skeletonItem}>
                  <span className={c.skeletonTag}>{tr('思维切入偏好')}</span>
                  <p>{tr('先看直觉类比与反例再展开公式推导，听到干巴巴的定义容易走神。')}</p>
                </div>
                <div className={c.skeletonItem}>
                  <span className={c.skeletonTag}>{tr('弹性分段节奏')}</span>
                  <p>{tr('连贯知识点拆成短段小步推进、降低门槛；独立概念适度展开讲透，不设生硬字数截断。')}</p>
                </div>
                <div className={c.skeletonItem}>
                  <span className={c.skeletonTag}>{tr('高频盲区护栏')}</span>
                  <p>{tr('做题容易忽略前提假设与隐含边界，追问时先确认适用条件再推进下一步。')}</p>
                </div>
              </div>
            </div>

            <div className={c.panel}>
              <div className={c.panelHead}>
                <h3 className={c.panelTitle}>
                  <Sparkles size={16} aria-hidden />
                  <span>{tr('动态更新，绝不黑箱')}</span>
                </h3>
                <span className={c.chip}>{tr('记忆页透明可控')}</span>
              </div>

              <p className={c.noteText}>
                {tr('在「记忆与洞察」页，你可以随时展开查看教练为你蒸馏出的学习 DNA：觉得哪条不准可以直接手工改写，或者一键恢复 AI 自动版本；在对话里纠正偏好后也会在后台无感刷新。')}
              </p>

              <p className={c.noteText}>
                {tr('同时，主教练每天零额外 Token 复盘工具与教学 Skill 的使用频率，你最常用的能力会自动靠前披露，不再用一堆僵硬规则替你做决定。')}
              </p>

              <div className={c.evalStrip}>
                <div className={c.evalText}>
                  <strong>{tr('真实模型 A/B 盲测对比')}</strong>
                  <span>{tr('6 章专业教材 · 4 组典型学习场景，独立评审盲打分')}</span>
                </div>
                <div className={c.evalScore}>
                  <span className={c.evalBefore}>6.4</span>
                  <span className={c.evalAfter}>9.3</span>
                  <span className={c.evalDelta}>+2.9</span>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </TourSection>
  )
}
