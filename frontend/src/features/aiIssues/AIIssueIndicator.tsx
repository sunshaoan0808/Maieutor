import { TriangleAlert } from 'lucide-react'
import { useShell } from '../../app/shell/shellStore'
import { trf } from '../../i18n'
import { IconButton } from '../../ui'
import { useAIIssues } from './useAIIssues'
import s from './aiIssues.module.css'

export function AIIssueIndicator({ ready }: { ready: boolean }) {
  const { items } = useAIIssues({ enabled: ready, poll: true })
  const openSettings = useShell(state => state.openSettings)
  const count = ready ? items.length : 0
  const label = count ? trf('查看模型问题（{0} 项）', [count]) : ''

  return (
    <>
      <span className={s.announcement} role="status">{label}</span>
      {count > 0 && (
        <IconButton id="ai-issue-indicator" className={s.indicator} label={label}
          tooltipSide="bottom" onClick={() => openSettings('ai', 'issues')}>
          <TriangleAlert aria-hidden />
        </IconButton>
      )}
    </>
  )
}
