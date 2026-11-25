import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Checkbox, Field, Input, Notice, Select } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { controlObsidianVaultSchedule, enrollObsidianVault, listObsidianVaultSchedules } from '../../services/obsidianImportApi'
import { useAuthStore } from '../../stores/authStore'
import { parseServerTime } from '../../lib/dates'

const STATUS = { active: '定时同步中', paused: '已暂停', revoked: '已撤销', expired: '授权已过期' }
const ERRORS = {
  vault_unavailable: '无法访问授权的 Vault，请检查挂载或重新授权。',
  partial_scan: '部分文件未读完，已有笔记已保留。',
  sync_failed: '本次同步失败，将自动重试。',
}
const INTERVAL_OPTIONS = [{ value: '60', label: '每 60 分钟' }, { value: '30', label: '每 30 分钟' }]
function formatTime(value: string): string {
  const date = parseServerTime(value)
  return date ? new Intl.DateTimeFormat(undefined, { dateStyle: 'short', timeStyle: 'short' }).format(date) : ''
}

export function VaultSchedulesPanel() {
  const owner = useAuthStore(st => st.user?.id)
  return owner ? <OwnedVaultSchedules key={owner} owner={owner} /> : null
}

function OwnedVaultSchedules({ owner }: { owner: number }) {
  const qc = useQueryClient()
  const queryKey = ['obsidian', 'schedules', owner]
  const schedules = useQuery({ queryKey, queryFn: listObsidianVaultSchedules, refetchInterval: 10_000 })
  const [path, setPath] = useState('')
  const [interval, setIntervalMinutes] = useState<30 | 60>(60)
  const [consent, setConsent] = useState(false)
  const mutation = useMutation({
    mutationFn: async (change: { connectionId: string; action: 'run_now' | 'pause' | 'resume' | 'revoke' | 'set_interval'; interval?: 30 | 60 } | null) => {
      if (change) await controlObsidianVaultSchedule(change.connectionId, change.action, change.interval)
      else await enrollObsidianVault(path.trim(), interval)
    },
    onSuccess: (_, change) => {
      if (!change) {
        setPath('')
        setConsent(false)
      }
      void qc.invalidateQueries({ queryKey })
    },
  })
  return (
    <section aria-label="定时同步">
      <h3>定时同步</h3>
      <p>服务器挂载好你的 Vault 后，授权启问定时读取 Markdown。输入该挂载目录内的相对路径。</p>
      <div style={{ display: 'grid', gap: 10 }}>
        <Field label="Vault 相对路径" htmlFor="vault-schedule-path" hint="填写子目录名称，或用 . 代表账号挂载目录">
          <Input id="vault-schedule-path" value={path} onChange={e => setPath(e.target.value)} maxLength={512} />
        </Field>
        <Select ariaLabel="定时同步频率" options={INTERVAL_OPTIONS} value={String(interval)}
          onValueChange={v => setIntervalMinutes(v === '30' ? 30 : 60)} />
        <Checkbox checked={consent} onCheckedChange={setConsent} label="授权读取这个 Vault" />
        <Button variant="soft" disabled={!consent || !path.trim() || mutation.isPending} onClick={() => mutation.mutate(null)}>
          授权并开始同步
        </Button>
        {mutation.isError && <Notice tone="danger">{getApiErrorMessage(mutation.error, '无法更新 Vault 同步')}</Notice>}
        {schedules.isError && <Button variant="ghost" onClick={() => void schedules.refetch()}>重试读取同步状态</Button>}
        {schedules.data?.map(row => (
          <Notice key={row.connection_id} title={row.display_name} tone={row.last_error_code ? 'warning' : undefined}>
            <div style={{ display: 'grid', gap: 8 }}>
              <span>{row.running ? '正在检查' : STATUS[row.status]}</span>
              {row.next_run_at && <span>下次同步 {formatTime(row.next_run_at)}</span>}
              {row.last_success_at && <span>上次成功同步 {formatTime(row.last_success_at)}</span>}
              {row.last_summary && <span>新增 {row.last_summary.created} · 更新 {row.last_summary.updated} · 冲突 {row.last_summary.conflicted}</span>}
              {row.last_error_code && <span>{ERRORS[row.last_error_code]}</span>}
              {(row.status === 'active' || row.status === 'paused') && (
                <>
                  <Select ariaLabel={`${row.display_name}同步频率`} options={INTERVAL_OPTIONS}
                    value={String(row.interval_minutes)} disabled={mutation.isPending}
                    onValueChange={v => mutation.mutate({ connectionId: row.connection_id, action: 'set_interval', interval: v === '30' ? 30 : 60 })} />
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {row.status === 'active' && <Button size="sm" variant="soft" disabled={row.running || mutation.isPending}
                      onClick={() => mutation.mutate({ connectionId: row.connection_id, action: 'run_now' })}>立即检查</Button>}
                    <Button size="sm" variant="ghost" disabled={mutation.isPending} onClick={() =>
                      mutation.mutate({ connectionId: row.connection_id, action: row.status === 'active' ? 'pause' : 'resume' })
                    }>{row.status === 'active' ? '暂停' : '恢复'}</Button>
                    <Button size="sm" variant="ghost" disabled={mutation.isPending}
                      onClick={() => mutation.mutate({ connectionId: row.connection_id, action: 'revoke' })}>撤销授权</Button>
                  </div>
                </>
              )}
            </div>
          </Notice>
        ))}
      </div>
    </section>
  )
}
