import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, BookOpen, Columns2, Network, Route, ZoomIn } from 'lucide-react'
import { tr, useLocaleStore } from '../../i18n'
import { useThemeStore } from '../../stores/themeStore'
import { BrandMark, Dialog } from '../../ui'
import controls from '../../ui/controls.module.css'
import s from './landing.module.css'

type Screen = 'hero' | 'library' | 'map' | 'today' | 'handoff' | 'correction' | 'retest' | 'remedy' | 'next' | 'route' | 'question'
type ScreenSize = [width: number, zhHeight: number, enHeight: number]
const screens = import.meta.glob<string>('./screens/*.webp', { eager: true, import: 'default', query: '?url' })
// Reserve the correct height before a lazy image arrives, including when following a deep link.
const screenSizes: Record<Screen, ScreenSize> = {
  hero: [2820, 1800, 1800], library: [2820, 1800, 1800], map: [2820, 1800, 1800],
  today: [1084, 550, 622], handoff: [1084, 402, 402], correction: [1084, 318, 514],
  retest: [1032, 390, 438], remedy: [1188, 324, 414], next: [1188, 542, 588],
  route: [1280, 1426, 1426], question: [936, 360, 438],
}
const detailSizes: Partial<Record<Screen, ScreenSize>> = {
  hero: [1000, 1000, 1000], library: [1000, 1000, 1000], map: [1000, 1000, 1000],
  route: [640, 730, 730], question: [640, 436, 478],
}

export function Screenshot({ name, alt, wide = false }: { name: Screen; alt: string; wide?: boolean }) {
  const locale = useLocaleStore(state => state.locale)
  const theme = useThemeStore(state => state.resolvedTheme)
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const suffix = `${locale === 'en-US' ? 'en' : 'zh'}${theme === 'dark' ? '-dark' : ''}`
  const src = screens[`./screens/${name}-${suffix}.webp`]
  const heightIndex = locale === 'en-US' ? 2 : 1
  const size = screenSizes[name]
  const detail = detailSizes[name]

  return (
    <>
      <button type="button" ref={button} className={s.screenButton} data-wide={wide || undefined}
        aria-label={`${tr('点击查看大图')} · ${alt}`} aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <picture key={src}>
          {detail && <source media={wide ? '(max-width: 640px)' : '(max-width: 480px), (min-width: 821px) and (max-width: 980px)'}
            width={detail[0]} height={detail[heightIndex]} srcSet={screens[`./screens/${name}-detail-${suffix}.webp`]} />}
          <img src={src} width={size[0]} height={size[heightIndex]}
            alt={alt} loading={wide ? 'eager' : 'lazy'} decoding="async" />
        </picture>
        <span className={s.zoomIcon}><ZoomIn size={16} aria-hidden /></span>
      </button>
      <Dialog title={alt} open={open} width={wide ? 85 : 52} onOpenChange={value => {
        setOpen(value)
        if (!value) button.current?.focus({ preventScroll: true })
      }}>
        <a href={src} target="_blank" rel="noopener noreferrer" title={tr('在新标签页打开原图文件')}>
          <img className={s.fullScreenImage} src={src} alt={alt} />
        </a>
      </Dialog>
    </>
  )
}

export function WorkspacePreview() {
  const [index, setIndex] = useState(0)
  const viewer = useRef<HTMLDivElement>(null)
  const views = [
    {
      name: 'hero', icon: Columns2, label: tr('边学边记'),
      alt: tr('教练用两条曲线讲解过拟合，旁边是同一章的分栏笔记'),
      caption: tr('把表格拖进笔记，补上自己的理解。'),
    },
    {
      name: 'library', icon: BookOpen, label: tr('教材精读'),
      alt: tr('资料库中显示上次读到的章节、原文摘录和课后习题入口'),
      caption: tr('从上次那页接着读，直接练书里的题。'),
    },
    {
      name: 'map', icon: Network, label: tr('可编辑导图'),
      alt: tr('教练对话中的章节导图，串起过拟合的表现、原因和改进方法'),
      caption: tr('把原理串成图，添上自己的例子。'),
    },
  ] as const
  const current = views[index]

  return (
    <section id="workspace" className={s.studySection}>
      <div className={s.container}>
        <div className={s.studyHeading}>
          <span className={s.sectionIndex}>{tr('学习工作台 · 界面示例')}</span>
          <h2 className={s.sectionTitle}>{tr('书、讲解、笔记，摊在一张桌上。')}</h2>
          <p>{tr('「为什么模型练得越久，做新题反而错得越多？」这节机器学习课，教练从第 8 轮讲起。')}</p>
        </div>
        <div className={s.workspace}>
          <div className={s.workspaceFrame} ref={viewer} aria-live="polite">
            <Screenshot name={current.name} alt={current.alt} wide />
          </div>
          <div className={s.workspaceTabs} role="group" aria-label={tr('学习工作台')}>
            {views.map(({ name, label, caption, icon: Icon }, i) => (
              <button key={name} type="button" aria-label={label} aria-pressed={index === i} onClick={() => {
                setIndex(i)
                if (viewer.current && viewer.current.getBoundingClientRect().bottom < 200) viewer.current.scrollIntoView({ block: 'center' })
              }}>
                <span><Icon size={17} aria-hidden />{label}</span>
                <small>{caption}</small>
              </button>
            ))}
          </div>
        </div>
      </div>
    </section>
  )
}

function CourseRoute() {
  const [focus, setFocus] = useState(1)
  const moments = [
    {
      step: tr('分清两条线'), say: tr('还是没看懂'),
      reply: tr('换成考试想想。绿线是做过的原题，橙线是没见过的新题。第 8 轮以后，原题错得少了，新题却错得更多了。'),
    },
    {
      step: tr('判断哪一轮该停'), say: tr('我只剩两分钟'),
      reply: tr('今天只看橙线。它在第 8 轮最低，往后又升了。要选一个做新题更稳的模型，就先留住第 8 轮的。'),
    },
    {
      step: tr('换个场景独立选'), say: tr('我想自己试'),
      reply: tr('好，先不提示。甲、乙两个模型都能预测房价。你会拿什么数据来决定用哪一个？'),
    },
  ]
  return (
    <div className={s.courseRoute}>
      <div className={s.routePlan}>
        <strong><Route size={18} aria-hidden />{tr('我的目标：自己选出更好的模型')}</strong>
        <ol role="list" aria-label={tr('教练建议的学习路线')}>
          {moments.map(({ step }, i) => <li key={step} aria-current={i === focus ? 'step' : undefined}>{step}</li>)}
        </ol>
      </div>
      <div className={s.steerDemo}>
        <div role="group" aria-labelledby="change-request">
          <small id="change-request">{tr('换一句话，看看教练怎么调整')}</small>
          {moments.map(({ say }, i) => (
            <button key={say} type="button" aria-pressed={i === focus} onClick={() => setFocus(i)}>{say}</button>
          ))}
        </div>
        <p aria-live="polite"><BrandMark size={22} sparkTone="live" /><span key={focus}>{moments[focus].reply}</span></p>
      </div>
    </div>
  )
}

export function ProductHighlights() {
  const features = [
    {
      name: 'handoff', time: tr('合上书时'), title: tr('「为什么不选最后一轮？」'),
      body: tr('今天先停在这儿。教练会带着你留下的疑问备课。同一章里换个对话，也不用从头交代。'),
      alt: tr('章节交接卡显示上次停点、待验证的内容和未解疑惑'),
    },
    {
      name: 'today', time: tr('第二天'), title: tr('「接着学，我只有十分钟。」'),
      body: tr('你已经分得清两条线，就跳过定义。这次换一组数据，自己判断哪一轮该停。时间不够，还能换个安排。'),
      alt: tr('今天的学习建议：接着看第 8 轮之后的两条曲线，可按时间调整'),
    },
    {
      name: 'correction', time: tr('讲到一半'), title: tr('「等等，我说的是另一条线。」'),
      body: tr('教练也会误判。澄清后，它可以回看原话，撤掉那张误记的卡。你也能手动移出，往后不用再复习这一条。'),
      alt: tr('本节小结根据后续澄清撤回误判卡，保留可溯源的复习卡'),
    },
    {
      name: 'retest', time: tr('过几天'), title: tr('「这次别给提示，我自己选。」'),
      body: tr('跟着提示改对，不算独立通过。换道题再试试：这回没有熟悉的曲线，只有两个预测房价的模型。'),
      alt: tr('延迟复测示例：将模型选择的原理用在房价预测上，查看原答和核对依据'),
    },
  ] as const

  return (
    <section className={s.section} id="compare" data-reveal="true">
      <div className={s.container}>
        <div className={s.studyHeading}>
          <span className={s.sectionIndex}>{tr('同一门课，接着往下学')}</span>
          <h2 className={s.sectionTitle}>{tr('隔了几天，还得从头讲一遍吗？')}</h2>
          <p className={s.sectionLead}>{tr('上次你已经看懂了两条线，只差一个问题：为什么不选最后一轮？教练就从这里接着讲。')}</p>
        </div>
        <CourseRoute />
        <div className={s.featureGrid}>
          {features.map(feature => (
            <article className={s.feature} key={feature.name}>
              <div className={s.featureCopy}>
                <span>{feature.time}</span>
                <h3>{feature.title}</h3>
                <p>{feature.body}</p>
              </div>
              <div className={s.featureImage}>
                <Screenshot name={feature.name} alt={feature.alt} />
              </div>
            </article>
          ))}
        </div>
      </div>
    </section>
  )
}

export function PracticePreview({ signedIn }: { signedIn: boolean }) {
  return (
    <section className={s.practicePreview} id="practice" data-reveal="true" aria-labelledby="practice-title">
      <div className={s.container}>
        <div className={s.studyHeading}>
          <span className={s.sectionIndex}>{tr('导入自己的题 · 实际操作截图')}</span>
          <h2 id="practice-title" className={s.sectionTitle}>{tr('做完一道题，关掉页面，再回来。')}</h2>
          <p>{tr('同一道咖啡店的题，两个账号，一次答错、一次答对。再从「今天」进入，你会看到两种不同的练习。')}</p>
        </div>
        <div className={s.returns}>
          <article>
            <h3>{tr('答错了，先补这一步')}</h3>
            <p>{tr('下单的人多了，下单率就更高吗？回看原答和讲评，才发现漏看了进店人数。')}</p>
            <Screenshot name="remedy" alt={tr('样题答错后，重开能回看自己的原答和判断依据')} />
          </article>
          <article>
            <h3>{tr('答对了，换个条件练')}</h3>
            <p>{tr('这次倒过来问：要超过昨天的下单率，今天至少得有几个人下单？')}</p>
            <Screenshot name="next" alt={tr('答对后换了一道题：有 200 人进店，要几人下单才能超过 15%？')} />
          </article>
        </div>
        <div className={s.sampleAction}>
          {!signedIn && <span>{tr('还没准备好自己的题？新用户可以先试一道内置样题。')}</span>}
          <Link to={signedIn ? '/today' : '/login'} className={`${controls.btn} ${controls.primary} ${controls.lg}`}>
            {signedIn ? tr('打开「今天」') : tr('登录体验')}<ArrowRight size={16} aria-hidden />
          </Link>
        </div>
      </div>
    </section>
  )
}
