import { BrandMark } from '../../ui'
import { tr } from '../../i18n'
import { cutBox, type Section } from '../coach/demoScenes'
import s from './landing.module.css'
import c from './nextLesson.module.css'

const cube: Section = { v: 2, scene: 'section', half: [1, 1, 1], normal: [1, 1, 1], t: 0 }

// Keep the angle of the cut fixed, varying only its distance from the centre.
function CutStudy({ position }: { position: number }) {
  const { vertices, edges, polygon } = cutBox(cube, position)
  const project = ([x, y, z]: number[]) => [89 + 44 * (.74 * x - .673 * y), 82 - 44 * (.35 * x + .385 * y + .854 * z)]
  const flat = polygon.map(([x, y]) => [300 + x * 38, 80 - y * 38])
  const list = (pts: number[][]) => pts.map(p => p.join(',')).join(' ')
  return (
    <svg className={c.study} viewBox="0 0 385 165" aria-hidden="true">
      <g stroke="currentColor" fill="none" strokeWidth="1.35">
        {edges.map(([i, j]) => <polyline key={`${i}-${j}`} points={list([project(vertices[i]), project(vertices[j])])} />)}
        <path d="M176 82h42m-8-6 8 6-8 6" opacity=".65" />
        <circle cx="300" cy="80" r="70" strokeDasharray="2 6" opacity=".6" />
      </g>
      {[polygon.map(project), flat].map((shape, i) => (
        <g key={i} stroke="var(--chalk)" fill="var(--chalk)">
          <polygon points={list(shape)} pathLength="1" strokeWidth="2.4" fillOpacity={i ? .24 : .62} />
          {shape.map(([x, y], j) => <circle key={j} cx={x} cy={y} r="3.6" stroke="#133e39" strokeWidth="1.4" />)}
        </g>
      ))}
    </svg>
  )
}

export function NextLesson() {
  const examples = [
    {
      reason: tr('因为正方体有六个面。'), position: -1.65,
      move: tr('下一课，先切掉一个角'),
      reply: tr('「正方体还是有六个面，怎么这次只切出了三条边？」'),
      why: tr('教练特意选了这一刀，帮你分清「一共有几个面」和「切到了几个面」。能指出三条边各在哪个面上，就可以往下学了。'),
    },
    {
      reason: tr('因为这一刀切到了六个面。'), position: -.55,
      move: tr('下一课，跳过数边，平移这一刀'),
      reply: tr('「还是切到六个面。刀往旁边挪一点，六条边还一样长吗？」'),
      why: tr('这一挪，六条边变成了三长三短。数边你已经会了，下一课就来弄懂，为什么边数没变，边长却变了。'),
    },
  ]
  return (
    <section id="next-lesson" className={c.board} aria-labelledby="next-title" data-reveal="true">
      <div className={s.container}>
        <header className={c.intro}>
          <span><BrandMark size={19} />{tr('启问课堂 · 备课示例')}</span>
          <h2 id="next-title">{tr('你合上书，教练开始为你备课。')}</h2>
          <p>{tr('教练对照教材，回看你的回答和疑问。明天再来，已经会的不用重学，卡住的那一步，换个例子讲。')}</p>
          <strong>{tr('两个人都答对了「六边形」。')}{' '}{tr('为什么下一课却不一样？')}</strong>
        </header>
        <div className={c.fork}>
          {examples.map(example => (
            <article key={example.position}>
              <h3>{tr('六边形，')}<mark>{example.reason}</mark></h3>
              <div className={c.move}><BrandMark size={18} />{example.move}</div>
              <CutStudy position={example.position} />
              <p>{example.reply}</p>
              <p className={c.why}>{example.why}</p>
            </article>
          ))}
        </div>
      </div>
    </section>
  )
}
