import { ArrowDown, ArrowRight, BookOpen, CalendarDays, NotebookPen, PenLine } from 'lucide-react'
import { tr } from '../../i18n'
import { BrandMark } from '../../ui'
import s from './landing.module.css'
import c from './studyRoles.module.css'

export function StudyRoles() {
  const jobs = [
    {
      icon: BookOpen, role: tr('当老师'), task: tr('备课、找讲解'),
      thought: tr('翻了三份讲义，都写着「显然」。可我不懂的偏偏就是这一步。'),
      help: tr('选中那句话，问「这一步怎么来的？」'),
      result: tr('教练对照教材备课，下次就从你没想通的这一步换个例子讲。'),
    },
    {
      icon: NotebookPen, role: tr('当助教'), task: tr('抄错题、挑新题'),
      thought: tr('错题抄了一整本，重做全对。我是学会了，还是记住答案了？'),
      help: tr('不用再抄，题目和你当时的答案都在。'),
      result: tr('过几天，教练换个条件再问。这回，你还会做吗？'),
    },
    {
      icon: CalendarDays, role: tr('当班主任'), task: tr('记进度、排复习'),
      thought: tr('又是第 42 页。学了这么久，我离目标到底还有多远？'),
      help: tr('看学习路线，知道自己走了多远。'),
      result: tr('打开「今天」，上次卡在哪儿、这回该练什么，都有着落。'),
    },
  ]

  return (
    <section id="study-roles" className={c.section} aria-labelledby="roles-title">
      <div className={s.container}>
        <div className={s.studyHeading}>
          <h2 id="roles-title" className={s.sectionTitle}>{tr('一个人自学，不用身兼四职。')}</h2>
          <p>{tr('好不容易挤出半小时，找完讲解、抄完错题，还剩几分钟能用来想题？')}</p>
        </div>

        <div className={c.spread}>
          <div className={c.labels}>
            <span>{tr('原来，除了当学生，还得……')}</span>
            <span><BrandMark size={21} sparkTone="live" />{tr('有了启问')}</span>
          </div>
          {jobs.map(({ icon: Icon, role, task, thought, help, result }) => (
            <article className={c.pair} key={role}>
              <div className={c.before}>
                <h3><Icon size={18} aria-hidden />{role}<span>{task}</span></h3>
                <p>{thought}</p>
              </div>
              <ArrowRight className={c.arrow} size={19} aria-hidden />
              <div className={c.after}>
                <span className={c.mobileLabel}><BrandMark size={17} sparkTone="live" />{tr('有了启问')}</span>
                <p><strong>{help}</strong> {result}</p>
              </div>
            </article>
          ))}
        </div>

        <div className={c.student}>
          <h3><PenLine size={19} aria-hidden />{tr('你来当学生')}</h3>
          <p>{tr('合上书，自己写出第一步，再讲清楚为什么这么写。')}</p>
          <a className={s.nextLink} href="#next-lesson">
            {tr('回到刚才的正方体，看看下一课')}<ArrowDown size={15} aria-hidden />
          </a>
        </div>
      </div>
    </section>
  )
}
