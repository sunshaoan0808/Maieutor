import { useState, type CSSProperties } from 'react'
import { ArrowDown, Check, Flag, MapPin, MoveHorizontal } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { cutBox } from '../coach/demoScenes'
import { Screenshot } from './ProductShowcase'
import s from './landing.module.css'
import g from './geometryLesson.module.css'
import c from './courseStory.module.css'

export function LearningRoute() {
  return (
    <section id="roadmap" className={s.studySection} aria-labelledby="route-title" data-reveal="true">
      <div className={`${s.container} ${c.spread}`}>
        <div className={c.routeCopy}>
          <span className={s.sectionIndex}>{tr('学习路线与进度 · 立体几何示例')}</span>
          <h2 id="route-title" className={s.sectionTitle}>
            {tr('书签还在第 42 页。')}<br />{tr('你已经走了一半。')}
          </h2>
          <p>{tr('最泄气的，是学了好几天，还觉得自己在原地。可昨天你还得跟着动画数边，今天合上书，已经能说清这一刀为什么切出了六边形。')}</p>
          <div className={c.progress}>
            <div><strong id="progress-label">{tr('这条路线上，你已掌握的知识点')}</strong><b>4 / 8</b></div>
            <progress max={8} value={4} aria-labelledby="progress-label" />
          </div>
          <ol className={c.stages} role="list">
            <li><Check size={18} aria-hidden /><strong>{tr('看懂立体图')}</strong><span>3 / 3</span></li>
            <li aria-current="step"><MapPin size={18} aria-hidden /><strong>{tr('判断截面形状')}</strong><em>{tr('你在这里')}</em><span>1 / 3</span></li>
            <li><Flag size={17} aria-hidden /><strong>{tr('设计切法')}</strong><span>0 / 2</span></li>
          </ol>
          <p>{tr('走完这条路线，你就能照着想要的形状设计切法。今天只走一步。切出来的都是六边形，为什么有的边一样长，有的却长短不一？')}</p>
          <a className={s.nextLink} href="#questions">{tr('看教练为什么挑这道题')}<ArrowDown size={15} aria-hidden /></a>
        </div>
        <div className={c.map}>
          <Screenshot name="route" alt={tr('启问学习路线：已验证 4 个知识点，正在辨别正六边形，下一步画出完整截面')} />
        </div>
      </div>
    </section>
  )
}

// The plane stretches with the solid: x + y + z = 0 becomes x + y + z / height = 0.
function stretch(height: number) {
  return cutBox({ v: 2, scene: 'section', half: [1, 1, height], normal: [1, 1, 1 / height], t: 0 }, 0)
}

const original = stretch(1)
const front = ([x, y]: number[]) => [334 + 46 * x, 127 - 46 * y]
const coords = (points: number[][]) => points.map(point => point.join(',')).join(' ')

function StretchDiagram() {
  const [height, setHeight] = useState(2)
  const cut = stretch(height)
  // cutBox centers the solid. Anchor its base as the top moves up.
  const project = ([x, y, z]: number[]) => [106 + 53 * (.56 * x - .83 * y), 127 + 53 * (.31 * x + .21 * y - .93 * (z + height - 2))]
  const corners = cut.vertices.map((_, i) => project([i & 1 ? 1 : -1, i & 2 ? 1 : -1, i & 4 ? height : -height]))
  const sideRatio = Math.max(...cut.lengths) / original.lengths[0]
  const result = height === 1 ? tr('六条等长') : tr('四长两短')

  function face(points: number[][]) {
    return (
      <g strokeWidth="4" strokeLinecap="round">
        <polygon points={coords(points)} fill="var(--slice)" fillOpacity=".12" />
        {points.map(([x, y], i) => {
          const next = (i + 1) % points.length
          const level = cut.points[i][2] === cut.points[next][2]
          return <line key={i} x1={x} y1={y} x2={points[next][0]} y2={points[next][1]}
            stroke={level ? 'var(--wire)' : 'var(--slice)'} />
        })}
        {points.map(([x, y], i) => <circle key={i} cx={x} cy={y} r="3" fill="var(--paper)" stroke="currentColor" strokeWidth="1.2" />)}
      </g>
    )
  }

  return (
    <figure className={c.diagram}>
      <div className={c.diagramTitle}><span>{tr('底面大小不变')}</span><strong>{result}</strong></div>
      <svg viewBox="0 0 444 256" aria-hidden="true">
        <g stroke="currentColor" strokeWidth="1.5" fill="none">
          {cut.edges.map(([a, b]) => <polyline key={`${a}-${b}`} points={coords([corners[a], corners[b]])}
            strokeDasharray={a === 0 ? '4 5' : undefined} opacity={a === 0 ? .32 : .62} />)}
          <path d="M201 127h36m-8-7 8 7-8 7" opacity=".5" />
          <polygon points={coords(original.polygon.map(front))} strokeDasharray="4 4" opacity=".45" />
        </g>
        {face(cut.points.map(project))}
        {face(cut.polygon.map(front))}
      </svg>
      <figcaption>
        <div className={c.ratios}>
          <span>{tr('顶面和底面的两条边')}<b>1.00×</b></span>
          <span>{tr('侧面的四条边')}<b>{sideRatio.toFixed(2)}×</b></span>
        </div>
        <label className={g.controls}>
          <span><MoveHorizontal size={16} aria-hidden />{tr('拖动改变高度')}</span>
          <input type="range" min={1} max={2} step={.01} value={height} aria-label={tr('竖直拉伸倍数')}
            aria-valuetext={trf('高度 {0} 倍，{1}，侧面的边长为原来的 {2} 倍', [height.toFixed(2), result, sideRatio.toFixed(2)])}
            style={{ '--progress': `${(height - 1) * 100}%` } as CSSProperties}
            onChange={event => setHeight(event.currentTarget.valueAsNumber)} />
          <b>{height.toFixed(2)}×</b>
        </label>
      </figcaption>
    </figure>
  )
}

export function QuestionDesign() {
  return (
    <section id="questions" className={c.questions} aria-labelledby="question-title" data-reveal="true">
      <div className={s.container}>
        <header className={s.studyHeading}>
          <span className={s.sectionIndex}>{tr('教练怎么出题 · 课堂示例')}</span>
          <h2 id="question-title" className={s.sectionTitle}>{tr('好题，问在你快想通的地方。')}</h2>
          <p>{tr('再考一次数边，太容易。直接算面积，又跳得太远。等你说清六条边是怎么来的，教练就换个条件，让你自己推一推哪几条边会变长。')}</p>
        </header>
        <div className={c.spread}>
          <div className={c.card}>
            <Screenshot name="question" alt={tr('单选题：把正方体连同正六边形截面竖直拉高到两倍，六条边会怎样？A 六条等长，B 三长三短，C 两长四短，D 四长两短')} />
          </div>
          <StretchDiagram />
          <div className={c.reasoning}>
            <h3>{tr('B「三长三短」，上一题明明是对的。')}</h3>
            <p>{tr('上次挪了切面，这次拉高的是整个正方体。要是你还在想上一张图，教练会提醒你看一条边。「顶面这条边的两端一起升高，会离得更远吗？」')}</p>
            <h3>{tr('选对了 D，还要追问吗？')}</h3>
            <p>{tr('只报一个 D，还看不出你是怎么想的。要是你已经说清「上下两条边没变，四条斜边的两端高低相差更大，所以变长了」，教练就不再追问。')}</p>
          </div>
        </div>
      </div>
    </section>
  )
}
