import { Button, Notice } from '../../ui'
import type { TodaySource } from './todayAvailability'
import type { useTodayData } from './useTodayData'

type Data = Pick<ReturnType<typeof useTodayData>,
  'criticalStates' | 'dashboard' | 'ctx' | 'tasks' | 'reviews'>

const FAILED: Record<TodaySource, string> = {
  dashboard: '学习概况暂时未能加载',
  goals: '目标信息暂时未能加载',
  tasks: '今日任务暂时未能加载',
  reviews: '到期复习暂时未能加载',
}
const STALE: Record<TodaySource, string> = {
  dashboard: '学习概况暂时未能更新',
  goals: '目标信息暂时未能更新',
  tasks: '今日任务暂时未能更新',
  reviews: '到期复习暂时未能更新',
}

/** Preserve usable sections and make missing or stale sources explicit. */
export function TodayDataNotices({ data }: { data: Data }) {
  const queries = { dashboard: data.dashboard, goals: data.ctx, tasks: data.tasks, reviews: data.reviews }
  return <>
    {(Object.keys(data.criticalStates) as TodaySource[]).map(source => {
      const state = data.criticalStates[source]
      if (state !== 'error' && state !== 'stale') return null
      return <Notice key={source} tone="danger" title={state === 'stale' ? STALE[source] : FAILED[source]}
        actions={<Button size="sm" variant="secondary" onClick={() => { void queries[source].refetch() }}>
          重试这一项
        </Button>}>
        {state === 'stale'
          ? '正在显示上次读取的内容，可能已经变化。其他可用内容仍可继续使用。'
          : '暂时无法确认这部分安排，不代表没有任务。其他可用内容仍可继续使用。'}
      </Notice>
    })}
  </>
}
