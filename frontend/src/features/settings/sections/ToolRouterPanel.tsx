import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Button, Field, Input, Notice, Select, SwitchField, toast } from '../../../ui'
import {
  getToolRouterSettings, updateToolRouterSettings,
  type AIProvider,
} from '../../../services/aiSettingsApi'
import { getApiErrorMessage } from '../../../services/apiClient'
import { Group } from '../SettingsDialog'
import s from './modelConnection.module.css'

export function ToolRouterPanel({ providers }: { providers: AIProvider[] }) {
  const query = useQuery({ queryKey: ['ai-settings', 'tool-router'], queryFn: getToolRouterSettings })
  const [enabled, setEnabled] = useState(false)
  const [providerName, setProviderName] = useState('')
  const [model, setModel] = useState('jev-latest')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!query.data) return
    setEnabled(query.data.enabled)
    setProviderName(query.data.provider_name ?? '')
    setModel(query.data.model ?? 'jev-latest')
  }, [query.data])

  async function save() {
    if (enabled && (!providerName || !model.trim())) {
      setError('启用前请先选择包含 API Key 的连接，并填写 JEV 模型 ID。')
      return
    }
    setBusy(true)
    setError('')
    try {
      const result = await updateToolRouterSettings({ enabled, provider_name: providerName || null, model: model.trim() || null })
      setEnabled(result.enabled)
      toast.success(result.enabled ? 'JEV 工具路由已启用' : 'JEV 工具路由已关闭')
      await query.refetch()
    } catch (cause) { setError(getApiErrorMessage(cause, '保存 JEV 路由失败')) }
    finally { setBusy(false) }
  }

  return <section className={s.toolRouterPanel} aria-label="JEV 智能路由">
    <div className={s.toolRouterTitle}>
      <div>
        <h3>JEV 智能路由 <span className={s.toolRouterOptional}>可选</span></h3>
        <p>JEV 可分别判断是否自动检索学习资料、是否进入工具调用；回答和工具执行仍由主模型负责。</p>
      </div>
      <span className={s.toolRouterState}>{query.data?.enabled ? '已启用' : '未启用'}</span>
    </div>
    {query.isError && <Notice tone="warning" actions={<Button size="sm" onClick={() => void query.refetch()}>重试</Button>}>JEV 设置暂时无法读取</Notice>}
    <SwitchField label="启用 JEV 路由" checked={enabled} disabled={busy || query.isPending || query.isError}
      onCheckedChange={setEnabled} description="默认关闭。启用后会向所选服务发送当前消息前 1800 字做两项意图判断；不会发送 Key，JEV 也不会执行工具。" />
    {enabled && <div className={s.toolRouterFields}>
      <Group title="选择 JEV 模型" desc="先在上方新增或保存 JEV 的请求协议、Base URL 和 API Key，再在这里指定它。">
        <div className={s.toolRouterInputs}>
          <Field label="JEV 所用连接">
            <Select ariaLabel="JEV 所用连接" disabled={busy} value={providerName} onValueChange={setProviderName}
              options={[{ value: '', label: '选择已配置的连接' }, ...providers.filter(p => p.enabled && p.api_key_masked).map(p => ({ value: p.provider_name, label: p.display_name }))]} />
          </Field>
          <Field label="JEV 模型 ID" htmlFor="jev-model-id">
            <Input id="jev-model-id" value={model} disabled={busy} onChange={e => setModel(e.target.value)} placeholder="jev-latest" maxLength={255} />
          </Field>
        </div>
      </Group>
    </div>}
    <p className={s.toolRouterHint}>失败或结果不确定时最多重试 2 次，随后保留原有自动检索及主模型工具调用流程。已指定的资料、用户明确要求的检索始终保留。JEV 不会替代主模型。</p>
    {error && <p className={s.optionError} role="alert">{error}</p>}
    <div className={s.toolRouterActions}>
      <Button size="sm" variant="secondary" loading={busy} disabled={query.isPending || query.isError} onClick={() => void save()}>保存 JEV 路由设置</Button>
    </div>
  </section>
}
