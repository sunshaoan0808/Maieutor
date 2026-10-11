import { Link } from 'react-router-dom'
import type { CoachAssessment, CoachUnderstanding } from '../../services/coachApi'
import s from './agent.module.css'

const STATUS: Record<string, string> = {
  candidate: '待验证', observing: '继续观察', contested: '出现反例',
  needs_review: '待复查', withdrawn: '已撤回', superseded: '已替代',
}
const OUTCOME: Record<string, string> = {
  completed: '记录了完成', abandoned: '记录了中止', helpful: '反馈有帮助',
  too_disruptive: '反馈打扰', too_hard: '反馈太难', too_easy: '反馈太简单',
  irrelevant: '反馈不相关', dismissed: '关闭建议', not_my_style: '反馈不适合',
}
const counts = (a: CoachAssessment) => `支持 ${a.support_groups}，反例 ${a.counter_groups}，未知 ${a.unknown_groups}`

export function CoachUnderstandingReview({ understanding: u }: { understanding: CoachUnderstanding }) {
  return <section aria-label="建议与判断变化" className={s.stack}>
    <h3>建议与判断变化</h3>
    <p className={s.meta}>根据已记录的学习行为重评。采纳、点击完成或主观反馈本身不代表已掌握，也不会自动确认假设。</p>
    {!u.outcome_known && <p className={s.meta}>行动结果尚未知；没有回复不会被视为失败。</p>}
    {u.hypotheses.length === 0 ? <p className={s.meta}>这条建议没有引用可追溯的阶段性假设，仍可回看行动记录。</p> :
      u.hypotheses.map(h => <div key={h.id}>
        {h.redacted ? <p>建议引用的依据已变化或删除，旧判断不再展示。</p> : <>
          <p>{h.statement}</p>
          <p className={s.meta}>建议生成时 v{h.generated_version}（依据 {h.evidence?.length ?? 0} 条）
            {h.generated && `：${STATUS[h.generated.status] || h.generated.status}；${counts(h.generated)}`}</p>
          {h.current && <p className={s.meta}>当前 v{h.current.version}：{STATUS[h.current.status] || h.current.status}；{counts(h.current)}</p>}
        </>}
      </div>)}
    {u.reassessments.map(r => <div key={r.event_id}>
      <p>{OUTCOME[r.outcome] || '已记录反馈'} · {r.source === 'domain_event' ? '来自学习记录' : '用户反馈'}</p>
      {r.state === 'analysis_disabled' ? <p className={s.meta}>阶段性分析未开启，已保留行动记录。</p> :
        <p className={s.meta}>{r.hypotheses.some(h => h.changed) ? '已依据新记录更新判断，可到阶段性理解查看修订及原始依据。' : '已检查当前记录，暂无足够新证据改变判断。'}</p>}
    </div>)}
    <Link to="/eda">查看阶段性理解、依据与纠正</Link>
  </section>
}
