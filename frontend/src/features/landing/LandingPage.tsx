import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, ArrowUpRight, Check, Copy, Moon, Play, Sun } from 'lucide-react'
import { Button, Wordmark, toast } from '../../ui'
import { tr, useLocaleStore } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import { useThemeStore } from '../../stores/themeStore'
import { useSourceCodeUrl } from '../../app/useSourceCodeUrl'
import { InteractiveShowcase, type ShowcaseActId } from './InteractiveShowcase'
import { ProactiveCoachShowcase } from './ProactiveCoachShowcase'
import { StrategyLab } from './StrategyLab'
import { RagAndNebula } from './RagAndNebula'
import { DistillationShowcase } from './DistillationShowcase'
import { AmbientParticles } from './AmbientParticles'
import { handleTiltLeave, handleTiltMove } from './useSpotlight'
import s from './landing.module.css'

const DEFAULT_REPO_URL = 'https://github.com/wlohf/Maieutor'

const PREBUILT_CMD = `git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml \\
  -f docker-compose.prebuilt.yml \\
  -f docker-compose.local.yml up -d`

const BUILD_CMD = `git clone https://github.com/wlohf/Maieutor.git && cd Maieutor
cp .env.example .env && nano .env
docker compose -f docker-compose.yml \\
  -f docker-compose.local.yml up -d --build`

export function LandingPage() {
  const locale = useLocaleStore(st => st.locale)
  const toggleLocale = useLocaleStore(st => st.toggleLocale)
  const isAuthenticated = useAuthStore(st => st.isAuthenticated)
  const resolvedTheme = useThemeStore(st => st.resolvedTheme)
  const toggleTheme = useThemeStore(st => st.toggle)
  const configuredRepoUrl = useSourceCodeUrl()
  const repoUrl = configuredRepoUrl || DEFAULT_REPO_URL

  const pageRef = useRef<HTMLDivElement | null>(null)
  const [activeAct, setActiveAct] = useState<ShowcaseActId>('socratic')
  const [videoOpen, setVideoOpen] = useState(false)
  const [deployMode, setDeployMode] = useState<'prebuilt' | 'build'>('prebuilt')
  const [copied, setCopied] = useState(false)
  const [scrollPct, setScrollPct] = useState(0)

  const currentCommand = deployMode === 'prebuilt' ? PREBUILT_CMD : BUILD_CMD

  // Live top reading progress hairline
  useEffect(() => {
    const onScroll = () => {
      const el = document.documentElement
      const max = Math.max(1, el.scrollHeight - window.innerHeight)
      setScrollPct(Math.min(100, Math.max(0, (window.scrollY / max) * 100)))
    }
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  // Gentle scroll-triggered reveal for sections
  useEffect(() => {
    const root = pageRef.current
    if (!root) return
    const nodes = [...root.querySelectorAll<HTMLElement>('[data-reveal="true"]')]
    const reduced = typeof window !== 'undefined' && Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)
    if (reduced || typeof IntersectionObserver === 'undefined') {
      nodes.forEach(n => n.setAttribute('data-visible', 'true'))
      return
    }
    const io = new IntersectionObserver(
      entries => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.setAttribute('data-visible', 'true')
            io.unobserve(entry.target)
          }
        }
      },
      { threshold: 0.08, rootMargin: '0px 0px -40px 0px' },
    )
    nodes.forEach(n => io.observe(n))
    return () => io.disconnect()
  }, [])

  const copyCommand = async () => {
    try {
      await navigator.clipboard?.writeText(currentCommand)
      setCopied(true)
      toast.success(tr('已复制部署命令'))
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      toast.error(tr('复制失败，请手动选中命令复制'))
    }
  }

  const featurePills: Array<{ label: string; href: string }> = [
    { label: tr('主动学习教练 Agent'), href: '#coach-agent' },
    { label: tr('全链路静默蒸馏'), href: '#distillation' },
    { label: tr('混合 RAG 知识库'), href: '#rag' },
    { label: tr('苏格拉底 / 费曼学习法'), href: '#strategies' },
    { label: tr('FSRS 间隔记忆卡'), href: '#strategies' },
    { label: tr('主动回忆与复测'), href: '#strategies' },
    { label: tr('墨砚日晷番茄钟'), href: '#strategies' },
    { label: tr('知识星图 & 学习路线'), href: '#systems' },
  ]

  const marqueeTop = [
    tr('主动学习教练 Agent'),
    tr('混合 RAG 知识库'),
    tr('苏格拉底追问 /socratic'),
    tr('费曼学习法 /feynman'),
    tr('FSRS 间隔记忆卡'),
    tr('主动回忆与延迟复测'),
    tr('墨砚日晷番茄钟'),
    tr('知识星图 Knowledge Nebula'),
  ]

  const marqueeBottom = [
    tr('划词临时追问小窗'),
    tr('PDF [P.N] 页码溯源'),
    tr('先草稿后确认写入'),
    tr('学习路线画布 /roadmap'),
    tr('ChatGPT MCP 协同'),
    tr('Obsidian 定时同步'),
    tr('本地 Ollama / LM Studio'),
    tr('10+ 内置学习 Skill'),
  ]

  return (
    <div ref={pageRef} className={s.page} id="top">
      <AmbientParticles />
      <header className={s.header}>
        <div className={s.scrollProgress} style={{ width: `${scrollPct}%` }} aria-hidden="true" />
        <div className={`${s.container} ${s.headerInner}`}>
          <a href="#top" className={s.brandLink} aria-label={tr('启问 Maieutor 首页')}>
            <Wordmark tile={26} variant="lockup" />
          </a>

          <nav className={s.nav} aria-label={tr('页面导航')}>
            <a href="#coach-agent" className={s.navLink}>{tr('主动教练')}</a>
            <a href="#strategies" className={s.navLink}>{tr('学习策略')}</a>
            <a href="#rag" className={s.navLink}>{tr('RAG 知识库')}</a>
            <a href="#systems" className={s.navLink}>{tr('核心系统')}</a>
            <a href="#deploy" className={s.navLink}>{tr('开源自部署')}</a>
          </nav>

          <div className={s.headerActions}>
            <button
              type="button"
              className={s.iconBtn}
              aria-label={resolvedTheme === 'dark' ? tr('切换到暖纸浅色') : tr('切换到炭墨深色')}
              onClick={e => toggleTheme(e.currentTarget)}
            >
              {resolvedTheme === 'dark' ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}
            </button>
            <Button
              size="sm"
              variant="ghost"
              className={s.localeBtn}
              aria-label={locale === 'zh-CN' ? tr('切换到英文') : 'Switch to Chinese'}
              onClick={toggleLocale}
            >
              中 / EN
            </Button>
            {isAuthenticated ? (
              <Link to="/today">
                <Button size="sm" variant="primary" iconRight={<ArrowRight size={14} />}>
                  {tr('进入学习舱')}
                </Button>
              </Link>
            ) : (
              <Link to="/login">
                <Button size="sm" variant="primary">
                  {tr('登录 / 开始')}
                </Button>
              </Link>
            )}
          </div>
        </div>
      </header>

      <main className={s.mainLayer}>
        {/* 1. Hero & Interactive 4-Act Stage */}
        <section className={s.hero}>
          <div className={s.heroBackdrop} aria-hidden="true" />
          <div className={s.container}>
            <div className={s.heroCopy}>
              <span className={`${s.eyebrow} ${s.enter1}`}>
                <span className={s.liveDot} aria-hidden="true" />
                <span>{tr('开源 · 可自部署 AI 学习教练')}</span>
              </span>

              <h1 className={`${s.heroTitle} ${s.enter2}`}>
                {locale === 'en-US' ? (
                  <>
                    Learn <mark>how to learn</mark>,
                    <br />
                    not just get answers.
                  </>
                ) : (
                  <>
                    不替你学，教你<mark>会学</mark>。
                  </>
                )}
              </h1>

              <p className={`${s.heroLead} ${s.enter3}`}>
                {tr(
                  '把私有 RAG 知识库、苏格拉底追问、费曼检验、主动回忆、FSRS 间隔记忆卡、墨砚番茄钟与知识星图融为一体——不只替你回答问题，更陪你把知识真正学透、记住。',
                )}
              </p>

              <div className={`${s.heroCtas} ${s.enter4}`}>
                <Link to={isAuthenticated ? '/today' : '/login'}>
                  <Button variant="primary" size="lg" iconRight={<ArrowRight size={16} />}>
                    {isAuthenticated ? tr('进入我的学习舱') : tr('开始使用')}
                  </Button>
                </Link>
                <Button
                  variant="secondary"
                  size="lg"
                  icon={<Play size={15} />}
                  onClick={() => {
                    setVideoOpen(true)
                    document.getElementById('showcase')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                  }}
                >
                  {tr('观看 60s 概念短片')}
                </Button>
                <a href="#deploy">
                  <Button variant="ghost" size="lg">
                    {tr('5 分钟自己部署')}
                  </Button>
                </a>
                <a
                  href={repoUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={s.githubLink}
                >
                  <span>GitHub</span>
                  <ArrowUpRight size={15} aria-hidden />
                </a>
              </div>

              <div className={`${s.pillRail} ${s.enter4}`} aria-label={tr('核心功能快速导航')}>
                {featurePills.map(pill => (
                  <a key={pill.label} href={pill.href} className={s.featurePill}>
                    {pill.label}
                  </a>
                ))}
              </div>
            </div>

            <div className={`${s.stageWrap} ${s.enter5}`} id="showcase">
              <InteractiveShowcase
                activeAct={activeAct}
                onSelectAct={setActiveAct}
                videoOpen={videoOpen}
                onVideoOpenChange={setVideoOpen}
              />
            </div>
          </div>
        </section>

        {/* Dual-track reverse marquee ribbon */}
        <div className={s.marqueeBand} aria-hidden="true">
          <div className={s.marqueeRow}>
            <div className={s.marqueeTrackLeft}>
              {[...marqueeTop, ...marqueeTop].map((item, idx) => (
                <span key={`t-${idx}`} className={s.marqueeChip}>
                  <span className={s.marqueeDotAmber} />
                  <span>{item}</span>
                </span>
              ))}
            </div>
          </div>
          <div className={s.marqueeRow}>
            <div className={s.marqueeTrackRight}>
              {[...marqueeBottom, ...marqueeBottom].map((item, idx) => (
                <span key={`b-${idx}`} className={s.marqueeChip}>
                  <span className={s.marqueeDotLive} />
                  <span>{item}</span>
                </span>
              ))}
            </div>
          </div>
        </div>

        {/* 2. Proactive Study Coach Agent */}
        <section className={s.section} id="coach-agent" data-reveal="true">
          <div className={s.container}>
            <div className={s.sectionHead}>
              <span className={s.sectionIndex}>01 · PROACTIVE AGENT COACH</span>
              <h2 className={s.sectionTitle}>{tr('不只是被动问答，一位会主动思考的学习教练 Agent')}</h2>
              <p className={s.sectionLead}>
                {tr('它会在后台结合你的资料、错题、复习欠债与专注节律自主巡检、调取工具并做分级决策——在恰当的时机通过悬浮伙伴球轻推你一步，但绝不越权改写你的任何数据。')}
              </p>
            </div>

            <ProactiveCoachShowcase />
          </div>
        </section>

        {/* 3. Interactive Pedagogy & Strategy Lab */}
        <section className={s.section} id="strategies" data-reveal="true">
          <div className={s.container}>
            <div className={s.sectionHead}>
              <span className={s.sectionIndex}>02 · PEDAGOGY ENGINE</span>
              <h2 className={s.sectionTitle}>{tr('把认知科学写进系统机制，而不只是写进提示词')}</h2>
              <p className={s.sectionLead}>
                {tr('点选下方 6 种经过验证的学习策略，看启问如何把它们拆解为真实交互、算法排程与证据闭环。')}
              </p>
            </div>

            <StrategyLab />
          </div>
        </section>

        <DistillationShowcase />

        {/* 3, 4, 5. RAG Knowledge Base, Complete Cockpit Bento & Comparison */}
        <RagAndNebula />

        {/* 6. Self-host & Ecosystem */}
        <section className={s.section} id="deploy" data-reveal="true">
          <div className={s.container}>
            <div className={s.sectionHead}>
              <span className={s.sectionIndex}>06 · SELF-HOST & STACK</span>
              <h2 className={s.sectionTitle}>{tr('开源、自部署，数据与模型完全由你掌控')}</h2>
              <p className={s.sectionLead}>
                {tr('MIT 开源许可，5 分钟即可在个人电脑或私有服务器上跑起来；不锁定厂商、不上传隐私。')}
              </p>
            </div>

            <div className={s.deployGrid}>
              <div className={s.capabilityList}>
                <div className={s.capabilityRow}>
                  <h3 className={s.capabilityTitle}>{tr('自由选择云端或本地模型')}</h3>
                  <p className={s.capabilityBody}>
                    {tr('网页内直接配置 DeepSeek、OpenAI、Claude、硅基流动，或接入本机 Ollama / LM Studio，并支持按对话、摘要、重排场景分别路由模型。')}
                  </p>
                </div>

                <div className={s.capabilityRow}>
                  <h3 className={s.capabilityTitle}>{tr('也能与 ChatGPT 协同（MCP）')}</h3>
                  <p className={s.capabilityBody}>
                    {tr('通过 MCP 与 OAuth 连接 ChatGPT，让日常对话沉淀为启问中的待确认学习记忆与复习线索，不必重复配置模型 Key。')}
                  </p>
                </div>

                <div className={s.capabilityRow}>
                  <h3 className={s.capabilityTitle}>{tr('数据可导出、可离线、可同步 Obsidian')}</h3>
                  <p className={s.capabilityBody}>
                    {tr('所有资料、笔记、错题与 FSRS 记忆卡均保存在你自己的数据库与存储卷中，支持一键导出完整学习档案与定时 Obsidian 同步。')}
                  </p>
                </div>
              </div>

              <div
                className={`${s.deployCard} ${s.spotCard} ${s.tiltCard}`}
                onPointerMove={e => handleTiltMove(e, 3.5)}
                onPointerLeave={handleTiltLeave}
              >
                <div className={s.deployHeader}>
                  <div className={s.deployTabs} role="tablist" aria-label={tr('部署方式')}>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={deployMode === 'prebuilt'}
                      className={s.deployTab}
                      onClick={() => setDeployMode('prebuilt')}
                    >
                      {tr('预构建镜像（推荐）')}
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={deployMode === 'build'}
                      className={s.deployTab}
                      onClick={() => setDeployMode('build')}
                    >
                      {tr('本地源码构建')}
                    </button>
                  </div>
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={copied ? <Check size={13} /> : <Copy size={13} />}
                    onClick={() => void copyCommand()}
                  >
                    {copied ? tr('已复制') : tr('复制命令')}
                  </Button>
                </div>
                <div className={s.deployBody}>
                  <pre className={s.codeBlock}>
                    <code>{currentCommand}</code>
                  </pre>
                  <p className={s.deployFoot}>
                    {tr('启动后访问 http://localhost 完成注册（全新安装的首位用户自动成为管理员），随后在网页里填入模型 Key 即可开始。')}
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 7. Closing */}
        <section className={s.closing} data-reveal="true">
          <div className={`${s.container} ${s.closingInner}`}>
            <p className={s.etymology}>
              {tr('「启」来自《论语》“不愤不启”；Maieutor 源自苏格拉底产婆术——用提问帮助你把知识真正想明白。')}
            </p>
            <div className={s.heroCtas} style={{ marginTop: 0 }}>
              <Link to={isAuthenticated ? '/today' : '/login'}>
                <Button variant="primary" size="lg" iconRight={<ArrowRight size={16} />}>
                  {isAuthenticated ? tr('回到学习舱') : tr('立即体验启问')}
                </Button>
              </Link>
              <a href={repoUrl} target="_blank" rel="noopener noreferrer">
                <Button variant="secondary" size="lg" iconRight={<ArrowUpRight size={15} />}>
                  {tr('查看 GitHub 仓库')}
                </Button>
              </a>
            </div>
          </div>
        </section>
      </main>

      <footer className={s.footer}>
        <div className={`${s.container} ${s.footerInner}`}>
          <span>{tr('启问 Maieutor · maieutor.com · MIT 开源许可证')}</span>
          <div className={s.footerLinks}>
            <a href="https://maieutor.com">{tr('官网')}</a>
            <Link to="/privacy">{tr('隐私说明')}</Link>
            <Link to="/login">{tr('登录')}</Link>
            <a href={repoUrl} target="_blank" rel="noopener noreferrer">GitHub</a>
          </div>
        </div>
      </footer>
    </div>
  )
}
