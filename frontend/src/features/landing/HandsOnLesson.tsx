import { useState } from 'react'
import { ArrowUpRight, Coffee, GitFork, LineChart, MousePointer2, Rows3, X } from 'lucide-react'
import { tr, useLocaleStore } from '../../i18n'
import { TeachingDemoCard } from '../coach/TeachingDemoCard'
import type { Scene } from '../coach/demoScenes'
import type { DemoSpec } from '../coach/teachingDemo'
import { TourSection } from './TourSection'
import s from './landing.module.css'

const curve: Scene = { v: 2, scene: 'curve', coeff: [0, 1, 0, 0], x: [-2, 3, 2], anchor: 1 }
const path: Scene = {
  v: 2, scene: 'path', nodes: ['S', 'A', 'B', 'T'],
  edges: [['S', 'A', 2], ['S', 'B', 3], ['A', 'T', 8], ['B', 'T', 2]],
}
const sort: Scene = { v: 2, scene: 'sort', method: 'insertion', values: [4, 7, 2, 6, 1] }

export function HandsOnLesson() {
  const locale = useLocaleStore(state => state.locale)
  return (
    <TourSection id="explore" icon={MousePointer2} label={tr('对话里的互动教具')}
      title={tr('卡在哪一步，就停在哪一步问。')}
      summary={tr('一句话能讲清的，直接讲。需要看变化时，教练可以画给你试。点「引用这一步」，连当时的数字一起带进追问。')}>
      <Examples key={locale} />
    </TourSection>
  )
}

function Examples() {
  const [index, setIndex] = useState(0)
  const [quote, setQuote] = useState('')
  const coffee: DemoSpec = {
    v: 1, unit: 'min', label: tr('煮咖啡用时'), x: [1, 8, 3],
    names: [tr('同时开始'), tr('一件件做')],
    plans: [['all', [tr('烤面包'), 5], [tr('煮咖啡'), 'x']], ['seq', [tr('烤面包'), 5], [tr('煮咖啡'), 'x']]],
  }
  const examples = [
    { icon: Coffee, spec: coffee, title: tr('咖啡快了两分钟，怎么还得等？'),
      insight: tr('同时开始，面包要烤 5 分钟。把咖啡从 3 分钟调到 1 分钟，省下的时间都用来等面包了。') },
    { icon: LineChart, spec: curve, title: tr('两点重合了，斜率怎么算？'),
      insight: tr('把动点拖到 1 附近，从左右两边试试。割线越来越贴近切线，斜率也越来越接近 2。') },
    { icon: GitFork, spec: path, title: tr('已经找到终点了，为什么还要找？'),
      insight: tr('第一次找到的路要走 10 分钟。再往前看一步，经过 B 只要 5 分钟。找到路和找到最短路，差在这里。') },
    { icon: Rows3, spec: sort, title: tr('插入排序时，2 是怎么跑到前面的？'),
      insight: tr('把播放停在 2 和 7 相遇的地方。2 要先越过 7，再越过 4，左边才重新排好。') },
  ]
  const current = examples[index]
  return (
      <div className={s.experiments}>
        <div className={s.experimentList} role="group" aria-label={tr('选择一个课堂例子')}>
          {examples.map(({ icon: Icon, title, insight }, i) => (
            <button key={title} type="button" aria-pressed={i === index} onClick={() => { setIndex(i); setQuote('') }}>
              <Icon size={18} aria-hidden />
              <span>{title}{index === i && <small>{insight}</small>}</span>
              <ArrowUpRight size={16} aria-hidden />
            </button>
          ))}
        </div>
        <div className={s.experimentCanvas}>
          <TeachingDemoCard key={index} spec={current.spec} onQuote={text => { setQuote(text); return true }} />
          {quote && <div className={s.snapshot} role="status">
            <button type="button" aria-label={tr('移除引用')} onClick={() => setQuote('')}><X size={15} /></button>
            <b>{tr('提问草稿 · 示例')}</b>
            <blockquote>{quote}</blockquote>
            {tr('刚才这一步，能换个说法吗？')}
          </div>}
        </div>
      </div>
  )
}
