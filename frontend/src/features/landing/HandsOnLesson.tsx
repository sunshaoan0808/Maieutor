import { useState } from 'react'
import { ArrowUpRight, Calculator, Coffee, GitFork, LineChart, MousePointer2, Quote, Rows3, Sparkles, X } from 'lucide-react'
import { tr, trf, useLocaleStore } from '../../i18n'
import { TeachingDemoCard } from '../coach/TeachingDemoCard'
import type { Scene } from '../coach/demoScenes'
import type { DemoSpec } from '../coach/teachingDemo'
import { TourSection } from './TourSection'
import s from './landing.module.css'
import p from './handsOnProfit.module.css'

const curve: Scene = { v: 2, scene: 'curve', coeff: [0, 1, 0, 0], x: [-2, 3, 2], anchor: 1 }
const path: Scene = {
  v: 2, scene: 'path', nodes: ['S', 'A', 'B', 'T'],
  edges: [['S', 'A', 2], ['S', 'B', 3], ['A', 'T', 8], ['B', 'T', 2]],
}
const sort: Scene = { v: 2, scene: 'sort', method: 'insertion', values: [4, 7, 2, 6, 1] }

function ProfitSimulatorCard({ onQuote }: { onQuote: (text: string) => void }) {
  const [revenue, setRevenue] = useState(10000)
  const [cost, setCost] = useState(6000)
  const [expense, setExpense] = useState(1500)

  const grossProfit = revenue - cost
  const netProfit = grossProfit - expense
  const grossMargin = revenue > 0 ? (grossProfit / revenue) * 100 : 0
  const netMargin = revenue > 0 ? (netProfit / revenue) * 100 : 0

  const costPct = Math.min(100, Math.max(0, (cost / Math.max(1, revenue)) * 100))
  const expensePct = Math.min(100 - costPct, Math.max(0, (expense / Math.max(1, revenue)) * 100))
  const profitPct = Math.max(0, 100 - costPct - expensePct)

  const fmt = (n: number) => `${n < 0 ? '-' : ''}¥${Math.abs(n).toLocaleString('en-US')}`

  const handleQuote = () => {
    onQuote(
      trf(
        '营业收入 {0}，直接采购成本 {1}，其他费用及税费 {2} → 毛利润 {3}（毛利率 {4}%），净利润 {5}（净利率 {6}%）。',
        [fmt(revenue), fmt(cost), fmt(expense), fmt(grossProfit), grossMargin.toFixed(1), fmt(netProfit), netMargin.toFixed(1)],
      ),
    )
  }

  return (
    <section className={p.card} data-scene="profit-simulator" aria-label={tr('生意利润模拟器')}>
      <div className={p.head}>
        <div className={p.titleWrap}>
          <span className={p.kicker}>
            <Sparkles size={12} aria-hidden />
            <span>{tr('Intelligent UI · 按需现场生成示例')}</span>
          </span>
          <h3 className={p.title}>{tr('生意利润模拟器')}</h3>
        </div>
        <button type="button" className={p.quoteBtn} onClick={handleQuote}>
          <Quote size={13} aria-hidden />
          <span>{tr('引用这一步')}</span>
        </button>
      </div>

      <div className={p.sliders}>
        <label className={p.field}>
          <span className={p.fieldTop}>
            <span>{tr('营业收入（元）')}</span>
            <strong>{fmt(revenue)}</strong>
          </span>
          <input
            type="range"
            className={p.range}
            min={2000}
            max={25000}
            step={500}
            value={revenue}
            aria-label={tr('营业收入（元）')}
            onChange={e => setRevenue(Number(e.target.value))}
          />
        </label>

        <label className={p.field}>
          <span className={p.fieldTop}>
            <span>{tr('直接采购成本（元）')}</span>
            <strong>{fmt(cost)}</strong>
          </span>
          <input
            type="range"
            className={p.range}
            min={500}
            max={18000}
            step={500}
            value={cost}
            aria-label={tr('直接采购成本（元）')}
            onChange={e => setCost(Number(e.target.value))}
          />
        </label>

        <label className={p.field}>
          <span className={p.fieldTop}>
            <span>{tr('其他经营费用及税费（元）')}</span>
            <strong>{fmt(expense)}</strong>
          </span>
          <input
            type="range"
            className={p.range}
            min={0}
            max={8000}
            step={250}
            value={expense}
            aria-label={tr('其他经营费用及税费（元）')}
            onChange={e => setExpense(Number(e.target.value))}
          />
        </label>
      </div>

      <div className={p.metrics}>
        <div className={p.metric} data-negative={grossProfit < 0 || undefined}>
          <span>{tr('毛利润')}</span>
          <strong>{fmt(grossProfit)}</strong>
        </div>
        <div className={p.metric} data-negative={grossMargin < 0 || undefined}>
          <span>{tr('毛利率')}</span>
          <strong>{grossMargin.toFixed(1)}%</strong>
        </div>
        <div className={p.metric} data-negative={netProfit < 0 || undefined}>
          <span>{tr('净利润')}</span>
          <strong>{fmt(netProfit)}</strong>
        </div>
        <div className={p.metric} data-negative={netMargin < 0 || undefined}>
          <span>{tr('净利率')}</span>
          <strong>{netMargin.toFixed(1)}%</strong>
        </div>
      </div>

      <div className={p.barWrap}>
        <div className={p.bar} aria-hidden="true">
          <div className={p.segCost} style={{ width: `${costPct}%` }} />
          <div className={p.segExpense} style={{ width: `${expensePct}%` }} />
          <div className={p.segProfit} style={{ width: `${profitPct}%` }} />
        </div>
        <div className={p.legend}>
          <span><i className={p.dotCost} />{tr('直接成本')}</span>
          <span><i className={p.dotExpense} />{tr('其他费用')}</span>
          <span><i className={p.dotProfit} />{tr('净利润')}</span>
        </div>
      </div>
    </section>
  )
}

export function HandsOnLesson() {
  const locale = useLocaleStore(state => state.locale)
  return (
    <TourSection id="explore" icon={MousePointer2} label={tr('通用交互式学习卡片 · Intelligent UI')}
      title={tr('卡在哪一步，就现场画一张给你试。')}
      summary={tr('不局限于固定学科演示——从财报毛利率、函数切线到算法步骤，需要看变化时，教练在安全沙盒里按需现场生成可调参数的交互卡片。点「引用这一步」，连当时的数字一起带进追问。')}>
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
    {
      icon: Calculator,
      kind: 'profit' as const,
      title: tr('毛利润、毛利率与净利润到底怎么分？'),
      insight: tr('把其他费用从 ¥1,500 拖高，毛利润纹丝不动，净利润却在往下掉——「毛」和「净」差的就是中间这层经营费用。'),
    },
    {
      icon: Coffee,
      kind: 'demo' as const,
      spec: coffee,
      title: tr('咖啡快了两分钟，怎么还得等？'),
      insight: tr('同时开始，面包要烤 5 分钟。把咖啡从 3 分钟调到 1 分钟，省下的时间都用来等面包了。'),
    },
    {
      icon: LineChart,
      kind: 'demo' as const,
      spec: curve,
      title: tr('两点重合了，斜率怎么算？'),
      insight: tr('把动点拖到 1 附近，从左右两边试试。割线越来越贴近切线，斜率也越来越接近 2。'),
    },
    {
      icon: GitFork,
      kind: 'demo' as const,
      spec: path,
      title: tr('已经找到终点了，为什么还要找？'),
      insight: tr('第一次找到的路要走 10 分钟。再往前看一步，经过 B 只要 5 分钟。找到路和找到最短路，差在这里。'),
    },
    {
      icon: Rows3,
      kind: 'demo' as const,
      spec: sort,
      title: tr('插入排序时，2 是怎么跑到前面的？'),
      insight: tr('把播放停在 2 和 7 相遇的地方。2 要先越过 7，再越过 4，左边才重新排好。'),
    },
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
          {current.kind === 'profit' ? (
            <ProfitSimulatorCard onQuote={text => setQuote(text)} />
          ) : (
            <TeachingDemoCard key={index} spec={current.spec} onQuote={text => { setQuote(text); return true }} />
          )}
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
