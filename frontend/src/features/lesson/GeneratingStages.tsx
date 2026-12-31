import { useEffect, useState } from 'react'
import { tr } from '../../i18n'
import s from './lesson.module.css'

/**
 * 生成本课讲解要十几秒。这里给的是有节奏的空窗：阶段文案 + 真实秒表 + 一句安抚。
 * 刻意不做百分比进度条——我们并不知道模型走到哪一步，假进度比没有进度更糟。
 */
export function stageFor(elapsedSec: number): string {
  if (elapsedSec < 3) return '正在读这一章的原文'
  if (elapsedSec < 8) return '在把要点理成顺序'
  return '还在写，再等一会儿'
}

export function GeneratingStages() {
  const [elapsed, setElapsed] = useState(0)

  useEffect(() => {
    const startedAt = Date.now()
    const timer = window.setInterval(() => {
      setElapsed(Math.floor((Date.now() - startedAt) / 1000))
    }, 500)
    return () => window.clearInterval(timer)
  }, [])

  return (
    <div className={s.genStage} role="status" aria-live="polite">
      <span className={s.genDot} aria-hidden />
      <span className={s.genStageText}>{tr(stageFor(elapsed))}</span>
      <span className={s.genStageClock}>{elapsed}s</span>
      <span className={s.genStageHint}>{tr('这一步要十几秒，不用刷新')}</span>
    </div>
  )
}
