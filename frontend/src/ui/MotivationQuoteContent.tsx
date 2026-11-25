/** Shared Today / Focus presentation of preset quotations in the UI language.
 * User-authored and AI-generated quotations remain verbatim.
 */
import { useLocaleStore, type Locale } from '../i18n'
import type { MotivationQuote } from '../services/motivationApi'

const ZH_PRESET_QUOTES: Record<string, string> = {
  'Small steps every day lead to big results.': '每天迈出一小步，长期会有大变化。',
  'Discipline is the bridge between goals and accomplishment.': '自律是连接目标与成果的桥梁。',
  'You are one study session away from better understanding.': '再学一次，你就可能理解得更透彻。',
  'Focus on progress, not perfection.': '关注进步，而不是追求完美。',
  'The best time to learn was yesterday. The next best is now.': '开始学习最好的时间是昨天，其次是现在。',
  'Keep showing up; the results will follow.': '持续行动，成果会逐渐显现。',
}

const EN_PRESET_QUOTES: Record<string, string> = {
  '不要因为走得太慢而停下脚步。': 'Do not stop because progress feels slow.',
  '今天的努力，是明天的底气。': 'Today’s effort builds tomorrow’s confidence.',
  '你比想象中更接近答案。': 'You are closer to the answer than you think.',
  '慢一点没关系，停下才会错过。': 'Slow is fine. Keep going.',
  '学习不是为了证明，而是为了成长。': 'Learn to grow, not to prove yourself.',
  '每一次专注，都是在为未来加码。': 'Every focused moment invests in your future.',
  '不怕慢，就怕站。': 'Slow progress beats standing still.',
  '让今天的自己，领先昨天的自己。': 'Become a little better than yesterday.',
  '每次复习，都是一次提升。': 'Every review is another step forward.',
  '知识会在坚持里发光。': 'Knowledge shines through persistence.',
  '学习的尽头是更自由的你。': 'Learning opens the door to more freedom.',
  '行动会消除焦虑。': 'Action reduces anxiety.',
  '专注当下，就是在雕刻未来。': 'Focus now to shape your future.',
  '你正在积累一个更强的自己。': 'You are becoming stronger with every step.',
}

export function displayMotivationQuote(quote: MotivationQuote, locale: Locale) {
  if (quote.source_type !== 'preset') return { content: quote.content, author: quote.author }
  const content = locale === 'zh-CN'
    ? ZH_PRESET_QUOTES[quote.content] ?? quote.content
    : EN_PRESET_QUOTES[quote.content] ?? quote.content
  const author = quote.author === 'Anonymous' && locale === 'zh-CN' ? '佚名'
    : quote.author === '佚名' && locale === 'en-US' ? 'Anonymous'
    : quote.author
  return { content, author }
}

export function MotivationQuoteContent({ quote, author = false }: {
  quote: MotivationQuote
  author?: boolean
}) {
  const locale = useLocaleStore(state => state.locale)
  const rendered = displayMotivationQuote(quote, locale)
  return <>
    {rendered.content}
    {author && rendered.author && <cite>— {rendered.author}</cite>}
  </>
}
