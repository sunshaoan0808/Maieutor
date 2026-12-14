import { useEffect, useState } from 'react'
import { tr } from '../../i18n'
import s from './lessonWrapup.module.css'

/**
 * 完成本课要跑一次批改 + 两次落库，通常几秒，慢的时候十几秒。
 * 原来只有一个转圈的按钮，学生不知道卡住没有；这里给出阶段文案 + 秒数 + 一句安抚。
 */
export function CompleteWaiting() {
  const [elapsed, setElapsed] = useState(0)

  useEffect(() => {
    const timer = window.setInterval(() => setElapsed((value) => value + 1), 1000)
    return () => window.clearInterval(timer)
  }, [])

  const stage =
    elapsed < 8
      ? tr('正在整理这一课的目标与要点…')
      : elapsed < 25
        ? tr('正在批改本课的题目，找出你真正卡住的地方…')
        : tr('还在算，不用重试，算完会自动跳过去。')

  return (
    <div className={s.waiting} role="status" aria-live="polite">
      <div className={s.waitingLine}>
        <span>{stage}</span>
        <span className={s.timer}>{elapsed}s</span>
      </div>
      <p className={s.empty}>{tr('这段时间可以先不动；算完会直接显示本课回顾。')}</p>
    </div>
  )
}
