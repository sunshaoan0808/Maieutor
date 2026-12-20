import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowDown, ArrowRight, ArrowUpRight, BookOpen, Check, Code2, Copy, MessagesSquare, Moon, Orbit, Play, Server, Sun } from 'lucide-react'
import { BrandMark, Button, Dialog, Wordmark, cx, toast } from '../../ui'
import controls from '../../ui/controls.module.css'
import { tr, useLocaleStore } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import { useThemeStore } from '../../stores/themeStore'
import { useSourceCodeUrl } from '../../app/useSourceCodeUrl'
import { InteractiveShowcase, type ShowcaseActId } from './InteractiveShowcase'
import { PracticePreview, ProductHighlights, WorkspacePreview } from './ProductShowcase'
import { GeometryLesson } from './GeometryLesson'
import { StudyRoles } from './StudyRoles'
import { NextLesson } from './NextLesson'
import { LearningRoute, QuestionDesign } from './CourseStory'
import { HandsOnLesson } from './HandsOnLesson'
import { ProactiveCoachShowcase } from './ProactiveCoachShowcase'
import { StrategyLab } from './StrategyLab'
import { BookTour, KnowledgeTour } from './RagAndNebula'
import { DistillationShowcase } from './DistillationShowcase'
import { TourSection } from './TourSection'
import { AmbientParticles } from './AmbientParticles'
import { handleTiltLeave, handleTiltMove } from './useSpotlight'
import s from './landing.module.css'

const DEFAULT_REPO_URL = 'https://github.com/wlohf/Maieutor'

function focusVideo() {
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  const video = document.querySelector<HTMLVideoElement>('#showcase video')
  video?.focus({ preventScroll: true })
  video?.scrollIntoView({ behavior: reduce ? 'instant' : 'smooth', block: 'center' })
}

const INSTALL = `git clone https://github.com/wlohf/Maieutor.git && cd Maieutor &&
python3 scripts/init_local_env.py &&`

const PREBUILT_CMD = `${INSTALL}
docker compose -f docker-compose.yml \\
  -f docker-compose.prebuilt.yml \\
  -f docker-compose.local.yml up -d --no-build`

const BUILD_CMD = `${INSTALL}
docker compose -f docker-compose.yml \\
  -f docker-compose.local.yml up -d --build`

const PS_INSTALL = `$ErrorActionPreference = 'Stop'
git clone https://github.com/wlohf/Maieutor.git
Set-Location Maieutor
if (Get-Command py -ErrorAction SilentlyContinue) { py -3 scripts/init_local_env.py } else { python scripts/init_local_env.py }`

const PS_BUILD_CMD = `${PS_INSTALL}
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build`

const PS_PREBUILT_CMD = `${PS_INSTALL}
docker compose -f docker-compose.yml -f docker-compose.prebuilt.yml -f docker-compose.local.yml up -d --no-build`

export function LandingPage() {
  const locale = useLocaleStore(st => st.locale)
  const toggleLocale = useLocaleStore(st => st.toggleLocale)
  const isAuthenticated = useAuthStore(st => st.isAuthenticated)
  const restoring = useAuthStore(st => st.isLoading)
  const checkAuth = useAuthStore(st => st.checkAuth)
  useEffect(() => {
    if (restoring && !isAuthenticated) void checkAuth()
  }, [restoring, isAuthenticated, checkAuth])
  const resolvedTheme = useThemeStore(st => st.resolvedTheme)
  const toggleTheme = useThemeStore(st => st.toggle)
  const configuredRepoUrl = useSourceCodeUrl()
  const repoUrl = configuredRepoUrl || DEFAULT_REPO_URL

  const pageRef = useRef<HTMLDivElement | null>(null)
  const [activeAct, setActiveAct] = useState<ShowcaseActId>('socratic')
  const [videoOpen, setVideoOpen] = useState(false)
  const [deployMode, setDeployMode] = useState<'prebuilt' | 'build'>('build')
  const [deployShell, setDeployShell] = useState<'posix' | 'powershell'>('posix')
  const [showInstall, setShowInstall] = useState(false)
  const [copied, setCopied] = useState(false)
  const progressRef = useRef<HTMLDivElement>(null)

  const currentCommand = deployShell === 'powershell'
    ? (deployMode === 'prebuilt' ? PS_PREBUILT_CMD : PS_BUILD_CMD)
    : (deployMode === 'prebuilt' ? PREBUILT_CMD : BUILD_CMD)
  const navigation = [
    ['next-lesson', tr('教练备课'), tr('备课')], ['roadmap', tr('学习路线'), tr('路线')],
    ['questions', tr('怎么出题'), tr('出题')], ['workspace', tr('学习工作台'), tr('工作台')],
    ['explore', tr('交互卡片'), tr('卡片')], ['distillation', tr('静默蒸馏'), tr('蒸馏')],
    ['compare', tr('如何续学'), tr('续学')], ['deploy', tr('开源自部署'), tr('开源')],
  ]

  // Screenshots, language changes and interactive examples can change the reading length.
  useEffect(() => {
    const root = pageRef.current
    if (!root) return
    const onScroll = () => {
      const max = Math.max(1, document.documentElement.scrollHeight - window.innerHeight)
      if (progressRef.current) progressRef.current.style.width = `${Math.min(100, Math.max(0, (window.scrollY / max) * 100))}%`
    }
    const revealAnchor = () => {
      const target = document.getElementById(window.location.hash.slice(1))
      if (!target || !root.contains(target)) return
      target.closest<HTMLElement>('[data-reveal]')?.setAttribute('data-visible', 'true')
      target.scrollIntoView({ block: 'start' })
    }
    revealAnchor()
    onScroll()
    const observer = new ResizeObserver(onScroll)
    observer.observe(root)
    window.addEventListener('hashchange', revealAnchor)
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      observer.disconnect()
      window.removeEventListener('hashchange', revealAnchor)
      window.removeEventListener('scroll', onScroll)
    }
  }, [])

  useEffect(() => {
    if (videoOpen) focusVideo()
  }, [videoOpen])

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
      { threshold: 0, rootMargin: '0px 0px 120px 0px' },
    )
    nodes.forEach(n => io.observe(n))
    return () => io.disconnect()
  }, [])

  const copyCommand = async () => {
    try {
      await navigator.clipboard.writeText(currentCommand)
      setCopied(true)
      toast.success(tr('已复制部署命令'))
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      toast.error(tr('复制失败，请手动选中命令复制'))
    }
  }

  const marqueeTop = [
    tr('没听懂，换个例子'),
    tr('先别告诉我答案'),
    tr('画张交互卡片让我调参数'),
    tr('今天只有十分钟'),
    tr('帮我把这章蒸馏成骨架'),
    tr('为什么不能反过来？'),
    tr('用我的教材讲'),
    tr('我想自己推一遍'),
  ]

  const marqueeBottom = [
    tr('昨天卡在哪儿了？'),
    tr('扫描版这一页帮我读一下'),
    tr('听听我讲得对不对'),
    tr('只给一点提示'),
    tr('帮我理一张导图'),
    tr('导出成 SKILL.md'),
    tr('能不能演示一下？'),
    tr('我刚才不是这个意思'),
  ]

  return (
    <div ref={pageRef} className={s.page} id="top">
      <AmbientParticles />
      <header className={s.header}>
        <div ref={progressRef} className={s.scrollProgress} aria-hidden="true" />
        <div className={`${s.container} ${s.headerInner}`}>
          <a href="#top" className={s.brandLink} aria-label={tr('启问 Maieutor 首页')}>
            <Wordmark tile={26} variant="lockup" />
          </a>

          <nav className={s.nav} aria-label={tr('页面导航')}>
            {navigation.map(([id, label, compact]) => <a key={id} href={`#${id}`} className={s.navLink}>
              <span>{label}</span><span>{compact}</span>
            </a>)}
            <a href={repoUrl} aria-label="GitHub" target="_blank" rel="noopener noreferrer" className={s.navLink}>
              <span>GitHub <ArrowUpRight size={13} aria-hidden /></span><span><Code2 size={16} aria-hidden /></span>
            </a>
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
            <Link to={isAuthenticated ? '/today' : '/login'} className={cx(controls.btn, controls.sm, controls.primary)}>
              {isAuthenticated ? tr('进入学习舱') : tr('登录 / 开始')}
              {isAuthenticated && <ArrowRight size={14} aria-hidden />}
            </Link>
          </div>
        </div>
      </header>

      <main className={s.mainLayer}>
        <section className={s.hero}>
          <div className={s.heroBackdrop} aria-hidden="true" />
          <div className={`${s.container} ${s.lessonHero}`}>
            <div className={s.heroCopy}>
              <span className={`${s.eyebrow} ${s.enter1}`}>
                <span className={s.liveDot} aria-hidden="true" />
                <span>{tr('你的 AI 学习教练')}</span>
              </span>

              <h1 className={`${s.heroTitle} ${s.enter2}`}>
                {locale === 'en-US' ? (
                  <>I get every step.<br />Until I try <mark>step one</mark>.</>
                ) : (
                  <>看答案，步步都懂。<br />自己做，<mark>第一步</mark>呢？</>
                )}
              </h1>

              <div className={`${s.heroLead} ${s.enter3}`}>
                <p>{tr('只想偷看一步，一翻页，整道题都看完了。')}</p>
                <p>{tr('跟启问说：「给个提示，剩下的我来。」')}</p>
                <p className={s.firstHint}>
                  <BrandMark size={22} sparkTone="live" />
                  <span>{tr('先看橙色切面上的一条边。')}<br />{tr('它落在正方体的哪个面上？')}</span>
                </p>
              </div>

              <div className={`${s.heroCtas} ${s.enter4}`}>
                <Link to={isAuthenticated ? '/today' : '/login?mode=register'} className={cx(controls.btn, controls.lg, controls.primary)}>
                  {isAuthenticated ? tr('进入我的学习舱') : tr('开始使用')}
                  <ArrowRight size={16} aria-hidden />
                </Link>
                <Button
                  variant="secondary"
                  size="lg"
                  icon={<Play size={15} />}
                  onClick={() => videoOpen ? focusVideo() : setVideoOpen(true)}
                >
                  {tr('看 90 秒短片')}
                </Button>
              </div>
              {!isAuthenticated && <p className={`${s.trialNote} ${s.enter5}`}>{tr('注册后免 Key 试做样题，自由对话需连接自己的模型。')}</p>}
              <a className={`${s.nextLink} ${s.enter5}`} href="#study-roles">
                {tr('备课、挑题、盯进度，哪些能交给教练？')}<ArrowDown size={15} aria-hidden />
              </a>
            </div>
            <div className={s.enter3}><GeometryLesson /></div>
          </div>
        </section>

        <StudyRoles />
        <NextLesson />
        <LearningRoute />
        <QuestionDesign />
        <WorkspacePreview />
        <ProductHighlights />

        <TourSection id="strategies" label={tr('学习方法')} icon={MessagesSquare}
          title={tr('说「我懂了」很容易。讲一遍呢？')}
          summary={tr('把你理解的讲给教练听。哪一句跳过了关键一步，哪一句已经讲得很清楚，一起对照着看。')}>
          <StrategyLab />
        </TourSection>
        <TourSection id="coach-agent" label={tr('主动教练')} icon={Orbit}
          title={tr('教练有准备，你随时能改主意。')}
          summary={tr('赶时间就挑一个重点，想深挖就顺着问题讲。就算已经备好了课，也先听你现在想学什么。')}>
          <ProactiveCoachShowcase />
        </TourSection>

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

        <HandsOnLesson />
        <PracticePreview signedIn={isAuthenticated} />
        <BookTour />
        <DistillationShowcase />
        <TourSection id="showcase" label={tr('精读一篇论文')} icon={BookOpen}
          title={tr('临时问个词，不打断整堂课。')}
          summary={tr('生词在旁边问，原文点一下就能核对。值得再想的那一句，可以留下做成复习卡。')}>
          <InteractiveShowcase
            activeAct={activeAct}
            onSelectAct={setActiveAct}
            videoOpen={videoOpen}
            onVideoOpenChange={setVideoOpen}
          />
        </TourSection>
        <KnowledgeTour />
        <TourSection id="deploy" label={tr('开源自部署')} icon={Server}
          title={tr('用你喜欢的 AI，留下自己的笔记。')}
          summary={tr('用网页版就能开始。想自己保管学习资料，也可以把启问装在自己的电脑或服务器上。')} bodyClassName={s.deployGrid}>
              <div className={s.capabilityList}>
                <div className={s.capabilityRow}>
                  <h3 className={s.capabilityTitle}>{tr('四大主流协议与本地模型自由切换')}</h3>
                  <p className={s.capabilityBody}>
                    {tr('支持 OpenAI Chat Completions / Responses、Anthropic Messages 与 Gemini 四大主流协议，也能直连本机 Ollama / LM Studio。')}
                  </p>
                </div>

                <div className={s.capabilityRow}>
                  <h3 className={s.capabilityTitle}>{tr('单 PostgreSQL 轻量化自部署，也能接回 ChatGPT')}</h3>
                  <p className={s.capabilityBody}>
                    {tr('零外置向量库与图库，一套 Docker 即可跑齐检索、图谱、蒸馏与记忆；也可通过 MCP 把 ChatGPT 里的学习记录带回启问。')}
                  </p>
                </div>

                <div className={s.capabilityRow}>
                  <h3 className={s.capabilityTitle}>{tr('蒸馏骨架一键导出 SKILL.md，笔记同步 Obsidian')}</h3>
                  <p className={s.capabilityBody}>
                    {tr('单章、整书或整个文件夹的认知骨架均可导出为标准 SKILL.md，学习档案与笔记随时带走，知识资产完全归你所有。')}
                  </p>
                </div>
              </div>

              <div
                className={`${s.openSource} ${s.spotCard} ${s.tiltCard}`}
                onPointerMove={e => handleTiltMove(e, 3.5)}
                onPointerLeave={handleTiltLeave}
              >
                <BrandMark size={52} sparkTone="live" />
                <strong>Maieutor</strong>
                <span>{tr('开源 · 可自部署 AI 学习教练')}</span>
                <div>
                  <a className={cx(controls.btn, controls.secondary)} target="_blank" rel="noopener noreferrer" href={repoUrl}>GitHub <ArrowUpRight size={15} aria-hidden /></a>
                  <Button variant="primary" onClick={() => setShowInstall(true)} aria-haspopup="dialog">{tr('查看部署命令')}</Button>
                </div>
              </div>
              <Dialog open={showInstall} onOpenChange={setShowInstall} title={tr('开源自部署')} width={44}>
              <div className={s.deployCard}>
                <div className={s.deployHeader}>
                  <div className={s.deployTabs} role="tablist" aria-label={tr('部署方式')}>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={deployMode === 'build'}
                      className={s.deployTab}
                      onClick={() => { setDeployMode('build'); setCopied(false) }}
                    >
                      {tr('本地源码构建')}
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={deployMode === 'prebuilt'}
                      className={s.deployTab}
                      onClick={() => { setDeployMode('prebuilt'); setCopied(false) }}
                    >
                      {tr('预构建镜像（需拉取权限）')}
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
                  <div
                    role="group"
                    aria-label={tr('终端环境')}
                    style={{ display: 'flex', gap: 6, marginBottom: 10 }}
                  >
                    <Button
                      size="sm"
                      variant={deployShell === 'posix' ? 'soft' : 'ghost'}
                      aria-pressed={deployShell === 'posix'}
                      onClick={() => { setDeployShell('posix'); setCopied(false) }}
                    >
                      macOS / Linux
                    </Button>
                    <Button
                      size="sm"
                      variant={deployShell === 'powershell' ? 'soft' : 'ghost'}
                      aria-pressed={deployShell === 'powershell'}
                      onClick={() => { setDeployShell('powershell'); setCopied(false) }}
                    >
                      Windows PowerShell
                    </Button>
                  </div>
                  <pre className={s.codeBlock}>
                    <code>{currentCommand}</code>
                  </pre>
                  <p className={s.deployFoot}>
                    {tr('首次安装需要 Git、Python 3 和 Docker Compose。已有配置不会被覆盖。')}{' '}
                    {tr('启动后访问 http://localhost 完成注册（全新安装的首位用户自动成为管理员），随后在网页里填入模型 Key 即可开始。')}
                  </p>
                </div>
              </div>
              </Dialog>
        </TourSection>

        <section className={s.closing} data-reveal="true">
          <div className={`${s.container} ${s.closingInner}`}>
            <span className={s.sectionIndex}>{tr('不替你学，教你会学。')}</span>
            <h2 className={s.sectionTitle}>{tr('翻到上次没读懂的那一页。')}</h2>
            <p className={s.etymology}>
              {tr('「启」来自《论语》“不愤不启”；Maieutor 源自苏格拉底产婆术——用提问帮助你把知识真正想明白。')}
            </p>
            <div className={s.heroCtas} style={{ marginTop: 0 }}>
              <Link to={isAuthenticated ? '/today' : '/login'} className={cx(controls.btn, controls.lg, controls.primary)}>
                {isAuthenticated ? tr('回到学习舱') : tr('立即体验启问')}
                <ArrowRight size={16} aria-hidden />
              </Link>
              <a href={repoUrl} target="_blank" rel="noopener noreferrer" className={cx(controls.btn, controls.lg, controls.secondary)}>
                {tr('查看 GitHub 仓库')}
                <ArrowUpRight size={15} aria-hidden />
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
