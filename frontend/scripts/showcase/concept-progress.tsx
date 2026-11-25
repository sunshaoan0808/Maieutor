// Design-review page for the concept progress feedback (F6). Real product
// components, synthetic data, an in-page API double; no backend or account.
// Build: node scripts/showcase/build.mjs <outDir>
import { useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router-dom'
import '/src/design/tokens.css'
import '/src/design/base.css'
import '/src/index.css'
import { useAuthStore } from '/src/stores/authStore'
import { setApiSessionUser } from '/src/services/sessionScope'
import { getLocale, useLocaleStore } from '/src/i18n'
import { Button, Toaster, TooltipProvider } from '/src/ui'
import { ConceptDotsMini, ConceptProgress, useSinceLastVisit } from '/src/ui/ConceptProgress'
import { ChapterQuizDialog } from '/src/features/learning/ChapterQuizDialog'
import { PracticeFeedback, type CoachPracticeFeedback } from '/src/features/coach/PracticeFeedback'
import { DayProgressCard } from '/src/features/today/DayProgressCard'
import { DayCompleteDialog } from '/src/features/today/DayCompleteDialog'
import type { ChapterProgressSnapshot, ConceptFact, PracticeWay } from '/src/services/learningApi'
import type { DayProgress } from '/src/services/dailyFeedbackApi'
import materials from '/src/features/materials/materials.module.css'
import './showcase.css'

const params = new URLSearchParams(location.search)
const en = params.get('locale') === 'en-US'
useLocaleStore.getState().setLocale(en ? 'en-US' : 'zh-CN')
document.documentElement.dataset.mxTheme = params.get('theme') === 'dark' ? 'dark' : 'light'
setApiSessionUser(4242)
useAuthStore.setState({ user: { id: 4242, username: 'demo', locale: getLocale(), email: 'demo@example.invalid',
  created_at: '2026-01-01T00:00:00Z' }, isAuthenticated: true, isLoading: false } as never)

const L = (zh: string, enText: string) => (en ? enText : zh)
const NAMES: Array<[string, string]> = [
  ['向量的定义', 'Vector definition'], ['模长', 'Magnitude'], ['向量加法', 'Vector addition'], ['数乘', 'Scalar multiple'],
  ['点积', 'Dot product'], ['叉积', 'Cross product'], ['投影', 'Projection'], ['线性组合', 'Linear combination'],
]
const fact = (i: number, ways: PracticeWay[], attention: ConceptFact['attention'] = null, at = '2026-10-15T08:00:00Z'): ConceptFact =>
  ({ id: 100 + i, name: L(...NAMES[i]), ways, attention, last_evidence_at: ways.length ? at : null })
const snapshot = (chapter: number, concepts: ConceptFact[], reason = 'evidence_insufficient'): ChapterProgressSnapshot => ({
  chapter_id: chapter, total_concepts: concepts.length, reason, concepts,
  observed_concepts: concepts.filter(c => c.ways.length).length,
  source_counts: {
    explanation: concepts.some(c => c.ways.includes('explanation')) ? 1 : 0,
    quiz: concepts.some(c => c.ways.includes('quiz')) ? 1 : 0,
    review: concepts.some(c => c.ways.includes('review')) ? 1 : 0,
    application: concepts.some(c => c.ways.includes('application')) ? 1 : 0,
  },
})
const BEFORE = snapshot(2, [fact(0, ['explanation', 'quiz'], null, '2026-10-13T08:00:00Z'), fact(1, ['explanation'], null, '2026-10-13T08:00:00Z'),
  fact(2, []), fact(3, []), fact(4, ['explanation'], null, '2026-10-13T08:00:00Z'), fact(5, []), fact(6, []), fact(7, [])])
const AFTER = snapshot(2, [fact(0, ['explanation', 'quiz'], null, '2026-10-13T08:00:00Z'), fact(1, ['explanation', 'quiz']),
  fact(2, ['quiz']), fact(3, ['quiz']), fact(4, ['explanation', 'quiz'], 'missed'), fact(5, []), fact(6, []), fact(7, [])])

const QUIZ = {
  id: 61, attempt_id: 'showcase-quiz', chapter_id: 2, study_session_id: null,
  chapter_title: L('第 2 章 向量运算', 'Chapter 2 · Vector operations'), status: 'completed',
  questions: [0, 1, 2].map(index => ({ index, question: '' })), answers: {}, score: 83, error_code: null,
  wrong_question_ids: {}, next_review_at: '2026-10-17T01:00:00Z',
  result: {
    score: 83, feedback: '', mastery_before: null, mastery_after: null, mastery_reason: 'evidence_insufficient',
    mastery: { coverage: 0.6, confidence: 0.4, observed_concepts: 5, total_concepts: 8, model_version: 'chapter-evidence-v1' },
    next_steps: [], progress_before: BEFORE, progress_after: AFTER,
    items: [
      { index: 0, verdict: 'correct', score: 100, concept_id: 102, question: L('两个向量相加，几何上怎么画？', 'How do you draw the sum of two vectors?'),
        user_answer: L('首尾相接，从第一个的起点连到第二个的终点。', 'Tip to tail, from the first start to the second end.'),
        reference_answer: L('三角形法则或平行四边形法则。', 'Triangle or parallelogram rule.'), explanation: L('完全正确。', 'Exactly right.') },
      { index: 1, verdict: 'correct', score: 100, concept_id: 103, question: L('2·(3, −1) 等于多少？', 'What is 2·(3, −1)?'),
        user_answer: '(6, −2)', reference_answer: '(6, −2)', explanation: L('每个分量都乘以 2。', 'Each component is doubled.') },
      { index: 2, verdict: 'partial', score: 50, concept_id: 104, question: L('点积为 0 说明什么？', 'What does a zero dot product mean?'),
        user_answer: L('两个向量平行。', 'The vectors are parallel.'), reference_answer: L('两个非零向量互相垂直。', 'Two non-zero vectors are perpendicular.'),
        explanation: L('方向想反了：点积为 0 是垂直，不是平行。', 'Reversed: zero means perpendicular, not parallel.') },
    ],
  },
}

const DAY: DayProgress = {
  day: '2026-10-15', time_zone: 'Asia/Shanghai', focus_minutes: 75, pomodoros: 3,
  reviews: { done: 4, items: 4, remembered: 3 }, evaluations: [{ id: 1, task_title: null, score: 85, verdict: '通过' }],
  quizzes: [{ id: 61, chapter_title: null, score: 83 }], mastery_changes: [], tasks_done: 3, tasks_total: 3,
  has_activity: true, due_reviews: 2, tomorrow_reviews: 3,
  goal_changes: [{ goal_id: 1, name: L('线性代数入门', 'Intro to linear algebra'), before: 40, after: 55 }], streak: 4,
  tomorrow_task: { id: 9, title: L('第 3 章 矩阵', 'Chapter 3 · Matrices') }, completion_ready: true,
  concepts_lit: [
    { chapter_id: 2, chapter_title: L('向量运算', 'Vector operations'), concepts: [
      { id: 101, name: L(...NAMES[1]), new: false }, { id: 102, name: L(...NAMES[2]), new: true },
      { id: 103, name: L(...NAMES[3]), new: true }, { id: 104, name: L(...NAMES[4]), new: false }] },
    { chapter_id: 3, chapter_title: L('矩阵乘法', 'Matrix product'), concepts: [
      { id: 201, name: L('矩阵的定义', 'Matrix definition'), new: true }, { id: 202, name: L('乘法规则', 'Product rule'), new: true },
      { id: 203, name: L('单位矩阵', 'Identity matrix'), new: true }] },
    { chapter_id: 4, chapter_title: L('线性方程组', 'Linear systems'), concepts: [
      { id: 301, name: L('高斯消元', 'Gaussian elimination'), new: true }] },
  ],
}

const PRACTICE: CoachPracticeFeedback = {
  recorded: true, event_id: 77, evidence_id: 88, verdict: 'partial', concept_name: L('点积', 'Dot product'),
  mastery_before: null, mastery_after: null, mastery_reason: 'evidence_insufficient', chapter_id: 2,
  progress_before: { ...AFTER, concepts: AFTER.concepts!.map(c => c.id === 104 ? { ...c, ways: ['explanation'] as PracticeWay[], attention: null } : c) },
  progress_after: AFTER,
}

// In-page API double: every request is answered here, nothing leaves the page.
const realFetch = window.fetch.bind(window)
window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url, location.href)
  if (!url.pathname.startsWith('/api/')) return realFetch(input, init)
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
  if (url.pathname.startsWith('/api/quiz/')) return json(QUIZ)
  if (url.pathname === '/api/learning/day-progress') return json(DAY)
  if (url.pathname.startsWith('/api/learner-model/')) {
    return json({ ...PRACTICE, revoked: true, progress_before: PRACTICE.progress_after, progress_after: PRACTICE.progress_before })
  }
  return json({})
}

const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })

function resetPlayback() {
  sessionStorage.clear()
  for (const key of Object.keys(localStorage)) {
    if (key.startsWith('mx-day-constellation') || key.startsWith('mx-lit-row') || key.startsWith('mnemox.chapter-quiz')) localStorage.removeItem(key)
  }
  // Pretend the learner last saw chapter 2 before this quiz, so two dots glow.
  localStorage.setItem('mx-concepts-seen:4242', JSON.stringify({
    '1': Object.fromEntries([0, 1, 2, 3, 4, 5].map(i => [String(11 + i), i % 3 === 0 ? 3 : 2])),
    '2': Object.fromEntries(BEFORE.concepts!.map(c => [String(c.id), c.ways.length])),
  }))
}
resetPlayback()

function Card({ title, note, children }: { title: string; note: string; children: ReactNode }) {
  return <section className="sc-card">
    <header><h2>{title}</h2><p>{note}</p></header>
    {children}
  </section>
}

function Outline() {
  const chapters = [
    { id: 1, title: L('第 1 章 向量基础', 'Ch 1 · Vector basics'), projection: snapshot(1, [0, 1, 2, 3, 4, 5].map(i => ({
      id: 11 + i, name: L(...NAMES[i]), ways: (i % 3 === 0 ? ['explanation', 'quiz', 'review'] : ['explanation', 'quiz']) as PracticeWay[],
      attention: i === 4 ? 'due' as const : null, last_evidence_at: '2026-10-10T08:00:00Z' }))) },
    { id: 2, title: L('第 2 章 向量运算', 'Ch 2 · Vector operations'), projection: AFTER },
    { id: 3, title: L('第 3 章 矩阵', 'Ch 3 · Matrices'), projection: snapshot(3, [0, 1, 2, 3, 4].map(i => ({ ...fact(i, []), id: 300 + i }))) },
    { id: 4, title: L('第 4 章 线性变换', 'Ch 4 · Linear maps'), projection: snapshot(4, [], 'no_concepts') },
  ]
  const glow = useSinceLastVisit('4242', chapters.filter(c => c.projection.concepts?.length)
    .map(c => ({ chapter_id: c.id, concepts: c.projection.concepts })))
  return <nav className={`${materials.outline} sc-outline`}>
    <p className={materials.outlineTitle}>{L('知识点进展', 'Concept progress')}</p>
    <ul className={materials.chapters}>
      {chapters.map(c => {
        const fresh = glow.get(c.id)
        const has = !!c.projection.concepts?.length
        return <li key={c.id} className={materials.chapter} data-has-dots={String(has)}>
          <span>{c.title}{fresh && <span className={materials.chapterFresh}>{en ? `${fresh.size} updated` : `新进展 ${fresh.size}`}</span>}</span>
          {has ? <ConceptDotsMini after={c.projection} glowIds={fresh} className={materials.chapterDots} />
            : <span>{L('未拆出知识点', 'No concepts yet')}</span>}
        </li>
      })}
    </ul>
  </nav>
}

function Showcase() {
  const [quizOpen, setQuizOpen] = useState(params.get('open') === 'quiz')
  const [dayOpen, setDayOpen] = useState(params.get('open') === 'day')
  const [round, setRound] = useState(0)
  const [mobile, setMobile] = useState(params.get('width') === '390')
  const replay = () => { resetPlayback(); setQuizOpen(false); setDayOpen(false); setRound(r => r + 1) }
  const go = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(location.search)
    for (const [key, value] of Object.entries(patch)) value == null ? next.delete(key) : next.set(key, value)
    location.search = next.toString()
  }
  return <div className="sc-page">
    <div className="sc-bar" data-capture-hide>
      <strong>{L('知识点点亮 · 设计预览', 'Concept progress · design preview')}</strong>
      <div className="sc-actions">
        <Button size="sm" variant="secondary" onClick={() => go({ theme: params.get('theme') === 'dark' ? null : 'dark' })}>
          {params.get('theme') === 'dark' ? L('浅色', 'Light') : L('深色', 'Dark')}</Button>
        <Button size="sm" variant="secondary" onClick={() => go({ locale: en ? null : 'en-US' })}>{en ? '中文' : 'English'}</Button>
        <Button size="sm" variant="secondary" onClick={() => setMobile(m => !m)}>{mobile ? L('桌面宽度', 'Desktop') : L('手机 390', 'Phone 390')}</Button>
        <Button size="sm" variant="primary" onClick={replay}>{L('全部重播', 'Replay all')}</Button>
      </div>
    </div>
    <p className="sc-lede">{L(
      '每次学习动作之后，点亮练到的知识点：颜色越深，表示用过的练习方式越多；琥珀色圈表示该复习或上次没答好。不显示编造的百分比。把鼠标放在圆点或练习方式上可以联动查看。',
      'After each learning action, the concepts you practised light up: deeper shades mean more practice ways; an amber ring means due or missed last time. No invented percentages. Hover dots or practice ways to explore.')}</p>
    <main className="sc-grid" data-mobile={String(mobile)} key={round}>
      <Card title={L('A · 章节小测之后', 'A · After a chapter quiz')} note={L('点「提交答案」打开真实的小测结果弹窗。', 'Opens the real quiz result dialog.')}>
        <ConceptProgress before={BEFORE} after={AFTER} playKey={`inline-${round}`} title={L('第 2 章 向量运算', 'Ch 2 · Vector operations')} />
        <div className="sc-row"><Button variant="primary" onClick={() => { localStorage.removeItem('mnemox.chapter-quiz:user:4242:chapter:2:session:none'); setQuizOpen(true) }}>
          {L('提交答案（模拟）', 'Submit answers (demo)')}</Button></div>
      </Card>
      <Card title={L('B · 教练对话里答题', 'B · Answering in coach chat')} note={L('练习自动记下，可以撤销；撤销会把变化倒放回去。', 'Recorded automatically; undo plays it backwards.')}>
        <div className="sc-bubble">
          <p>{L('不完全对：点积为 0 说明两个非零向量互相垂直，而不是平行。', 'Not quite: a zero dot product means two non-zero vectors are perpendicular, not parallel.')}</p>
          <PracticeFeedback records={[PRACTICE]} />
        </div>
      </Card>
      <Card title={L('C · 资料目录', 'C · Material outline')} note={L('上次来过之后新点亮的知识点会发光两下。', 'Concepts lit since your last visit pulse twice.')}>
        <Outline />
      </Card>
      <Card title={L('D · 今天页', 'D · Today')} note={L('今天点亮的知识点，第一次练到的带光晕。', "Today's concepts; first-time ones carry a halo.")}>
        <DayProgressCard />
      </Card>
      <Card title={L('E · 今天的任务全部完成', 'E · All of today’s tasks done')} note={L('星星逐个点亮，同一章连成星座。', 'Stars light up one by one and join by chapter.')}>
        <Button variant="primary" onClick={() => { localStorage.removeItem('mx-day-constellation:2026-10-15'); setDayOpen(true) }}>
          {L('完成最后一件任务（模拟）', 'Finish the last task (demo)')}</Button>
      </Card>
      <Card title={L('F · 其他状态', 'F · Other states')} note={L('没拆出知识点、还没练过、静态（不重播）。', 'No concepts, nothing practised, static.')}>
        <ConceptProgress after={snapshot(4, [], 'no_concepts')} emptyAction={<Button size="sm" variant="soft">{L('拆出知识点', 'Find concepts')}</Button>} />
        <ConceptProgress after={snapshot(3, [0, 1, 2, 3, 4].map(i => ({ ...fact(i, []), id: 300 + i })))} />
      </Card>
    </main>
    {quizOpen && <ChapterQuizDialog open onOpenChange={setQuizOpen} chapterId={2} />}
    {dayOpen && <DayCompleteDialog progress={DAY} onClose={() => setDayOpen(false)} />}
  </div>
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={client}>
    <BrowserRouter>
      <TooltipProvider><Showcase /><Toaster /></TooltipProvider>
    </BrowserRouter>
  </QueryClientProvider>,
)
