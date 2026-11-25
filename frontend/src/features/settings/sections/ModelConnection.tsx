import { useState, type ReactNode } from 'react'
import { ChevronDown, KeyRound, SlidersHorizontal, Zap } from 'lucide-react'
import { Button, Checkbox, Field, Input, Notice, Select, toast } from '../../../ui'
import {
  createProvider, probeProviderConnection, probeProviderModels, searchProviderModels, testProvider, updateProvider,
  type AIProtocol, type AIProvider, type TestResult,
} from '../../../services/aiSettingsApi'
import { modelFailureMessage, modelRequestError } from '../../../services/modelFailure'
import { tr } from '../../../i18n'
import { getProviderModels } from '../../coach/chatModelOptions'
import { Group } from '../SettingsDialog'
import { ConnectionOptions } from './ConnectionOptions'
import { ModelCatalog } from './ModelCatalog'
import s from './modelConnection.module.css'

const PROTOCOLS: Array<{ value: AIProtocol; label: string; url: string }> = [
  { value: 'chat_completions', label: 'OpenAI Chat Completions', url: 'https://api.openai.com/v1' },
  { value: 'responses', label: 'OpenAI Responses', url: 'https://api.openai.com/v1' },
  { value: 'messages', label: 'Anthropic Messages', url: 'https://api.anthropic.com' },
  { value: 'gemini_generate_content', label: 'Gemini GenerateContent', url: 'https://generativelanguage.googleapis.com/v1beta' },
]

const QUICK_PRESETS: Array<{
  key: string
  label: string
  protocol: AIProtocol
  url: string
  name: string
  id: string
  defaultKey?: string
  local?: boolean
}> = [
  { key: 'deepseek', label: 'DeepSeek', protocol: 'chat_completions', url: 'https://api.deepseek.com/v1', name: 'DeepSeek', id: 'deepseek' },
  { key: 'openai', label: 'OpenAI', protocol: 'chat_completions', url: 'https://api.openai.com/v1', name: 'OpenAI', id: 'openai' },
  { key: 'anthropic', label: 'Claude', protocol: 'messages', url: 'https://api.anthropic.com', name: 'Claude', id: 'claude' },
  { key: 'siliconflow', label: '硅基流动', protocol: 'chat_completions', url: 'https://api.siliconflow.cn/v1', name: 'SiliconFlow', id: 'siliconflow' },
  { key: 'ollama', label: 'Ollama (本地)', protocol: 'chat_completions', url: 'http://localhost:11434/v1', name: 'Ollama', id: 'ollama', defaultKey: 'ollama', local: true },
  { key: 'lmstudio', label: 'LM Studio (本地)', protocol: 'chat_completions', url: 'http://localhost:1234/v1', name: 'LM Studio', id: 'lm-studio', defaultKey: 'lm-studio', local: true },
]

function parseUrl(value: string) {
  try {
    const url = new URL(value)
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url : null
  } catch { return null }
}

interface ModelConnectionProps {
  provider?: AIProvider
  primary?: AIProvider
  locked: boolean
  onLock: (locked: boolean) => void
  onSaved: (provider: AIProvider) => void
  onDeleted: (providerName: string) => void
  routeOverride?: string
  children?: ReactNode
}

export function ModelConnection({ provider, primary, locked, onLock, onSaved, onDeleted, routeOverride, children }: ModelConnectionProps) {
  const initialProtocol = provider?.api_protocol ?? 'chat_completions'
  const officialUrl = (protocol: AIProtocol) => PROTOCOLS.find(item => item.value === protocol)!.url
  const initialUrl = provider ? provider.base_url || officialUrl(initialProtocol) : ''
  const [protocol, setProtocol] = useState(initialProtocol)
  const [baseUrl, setBaseUrl] = useState(initialUrl)
  const [urlTouched, setUrlTouched] = useState(false)
  const [key, setKey] = useState('')
  const [name, setName] = useState('')
  const [identifier, setIdentifier] = useState('')
  const [selected, setSelected] = useState(() => provider ? getProviderModels(provider) : [])
  const [preferred, setPreferred] = useState(provider?.model || selected[0] || '')
  const [catalog, setCatalog] = useState<string[] | null>(null)
  const [promote, setPromote] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const [action, setAction] = useState<'fetch' | 'preview' | 'verify' | 'save' | null>(null)
  const [testId, setTestId] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<TestResult | null>(null)

  const url = parseUrl(baseUrl.trim())
  const savedKey = Boolean(provider?.api_key_masked && !provider.requires_key_confirmation)
  const originChanged = savedKey && url != null && url.origin !== parseUrl(initialUrl)?.origin
  const canConnect = Boolean(url && (key.trim() || (savedKey && !originChanged)))
  const enabled = provider?.enabled !== false
  const useAsPrimary = enabled && (provider?.is_active || !primary || promote)
  const ready = canConnect && Boolean(preferred)

  function clearDiscovery() {
    setCatalog(null)
    setFeedback(null)
  }
  function selectModels(next: string[]) {
    setSelected(next)
    if (!next.includes(preferred)) setPreferred(next[0] ?? '')
    setFeedback(null)
  }
  function connection() {
    return { api_protocol: protocol, base_url: baseUrl.trim(), ...(key.trim() ? { api_key: key.trim() } : {}) }
  }
  function check(model: string) {
    const request = { ...connection(), model }
    return provider ? testProvider(provider.provider_name, request) : probeProviderConnection(request)
  }
  async function run(kind: NonNullable<typeof action>, work: () => Promise<void>) {
    if (locked || action) return
    onLock(true)
    setAction(kind)
    setFeedback(null)
    try {
      await work()
    } catch (error) {
      setFeedback({ success: false, message: modelRequestError(error) })
    } finally {
      setTestId(null)
      setAction(null)
      onLock(false)
    }
  }
  function fetchModels() {
    void run('fetch', async () => {
      const config = connection()
      const result = provider
        ? await searchProviderModels(provider.provider_name, { ...config, model_hint: preferred || undefined })
        : await probeProviderModels({ ...config, model: preferred || undefined })
      setCatalog([...new Set(result.models.map(id => id.trim()).filter(Boolean))])
    })
  }
  function preview(model: string) {
    void run('preview', async () => {
      setTestId(model)
      const result = await check(model)
      setFeedback({ success: result.success, model, message: result.success
        ? tr('连接测试通过。') : modelFailureMessage(result.code, result.message, result.upstream_status) })
    })
  }
  function save(verify: boolean) {
    if (!url || !ready) return
    void run(verify ? 'verify' : 'save', async () => {
      if (verify) {
        const result = await check(preferred)
        if (!result.success) {
          setFeedback({ success: false, model: preferred, message: modelFailureMessage(result.code, result.message, result.upstream_status) })
          return
        }
      }
      const data = {
        ...connection(), model: preferred, available_models: selected,
        ...(useAsPrimary && !provider?.is_active ? { make_active: true } : {}),
      }
      const saved = provider ? await updateProvider(provider.provider_name, data)
        : await createProvider({ ...data, display_name: name.trim() || url.host.slice(0, 100), provider_name: identifier.trim() || undefined })
      setKey('')
      setPromote(false)
      const message = verify ? tr('测试通过，连接配置已保存。') : tr('连接配置已保存。')
      setFeedback({ success: true, message, model: preferred })
      onSaved(saved)
      toast.success(message)
    })
  }

  const busy = locked || action !== null
  const isLocalEndpoint = !!url && /^(?:localhost|127\.0\.0\.1|host\.docker\.internal)$/i.test(url.hostname)
  return (
    <>
      <div className={s.credentials}>
        {!provider && (
          <div className={s.presetRow} aria-label={tr('常用服务商预设')}>
            <span className={s.presetLabel}>{tr('快捷预设')}</span>
            {QUICK_PRESETS.map(preset => (
              <button
                key={preset.key}
                type="button"
                className={baseUrl.trim() === preset.url ? `${s.presetChip} ${s.presetChipActive}` : s.presetChip}
                disabled={busy}
                onClick={() => {
                  setProtocol(preset.protocol)
                  setBaseUrl(preset.url)
                  setName(preset.name)
                  setIdentifier(preset.id)
                  if (preset.defaultKey && !key.trim()) setKey(preset.defaultKey)
                  clearDiscovery()
                }}
              >
                {tr(preset.label)}
              </button>
            ))}
          </div>
        )}
        <div className={s.address}>
          <Field label="请求协议" htmlFor="ai-protocol">
            <Select id="ai-protocol" ariaLabel="请求协议" value={protocol} options={PROTOCOLS} disabled={busy}
              onValueChange={value => {
                const next = value as AIProtocol
                if (baseUrl === officialUrl(protocol)) setBaseUrl(officialUrl(next))
                setProtocol(next)
                clearDiscovery()
              }} />
          </Field>
          <Field label="Base URL" htmlFor="ai-base-url"
            hint={isLocalEndpoint ? tr('Docker 部署连接宿主机 Ollama / LM Studio 时，请将 localhost 改为 host.docker.internal 并在 .env 开启 ALLOW_PRIVATE_AI_ENDPOINTS=true。') : undefined}
            error={urlTouched && baseUrl.trim() && !url ? '请输入完整的 HTTP 或 HTTPS 地址' : undefined}>
            <Input id="ai-base-url" type="url" spellCheck={false} autoComplete="off" disabled={busy} value={baseUrl}
              placeholder={officialUrl(protocol)} onBlur={() => setUrlTouched(true)}
              onChange={event => { setBaseUrl(event.target.value); clearDiscovery() }} />
          </Field>
        </div>
        <Field label="API Key" htmlFor="ai-api-key" hint={originChanged ? '服务地址已更换，请输入该地址的 Key。' :
          provider?.requires_key_confirmation ? tr('请重新输入自己的 API Key 以启用此连接。') : undefined}>
          <Input id="ai-api-key" type="password" autoComplete="new-password" spellCheck={false} prefix={<KeyRound />}
            placeholder={savedKey && !originChanged ? `已保存 ${provider?.api_key_masked}，留空沿用` : '输入 API Key'}
            value={key} disabled={busy} onChange={event => { setKey(event.target.value); clearDiscovery() }} />
        </Field>
      </div>
      <ModelCatalog catalog={catalog} selected={selected} onChange={selectModels} onFetch={fetchModels} onTest={preview}
        canConnect={canConnect} busy={busy} fetching={action === 'fetch'} testing={testId} />
      <div className={s.defaults}>
        <div className={s.defaultLine}>
          <Field label={useAsPrimary ? '主用模型' : '连接默认模型'} htmlFor="ai-default-model">
            <Select id="ai-default-model" value={preferred} placeholder="先勾选可用模型" disabled={!selected.length || busy}
              onValueChange={value => { setPreferred(value); setFeedback(null) }} options={selected.map(value => ({ value, label: value }))} />
          </Field>
          <div className={s.saveActions}>
            <Button variant="ghost" disabled={busy || !ready} loading={action === 'save'} onClick={() => save(false)}>仅保存</Button>
            <Button variant="primary" icon={<Zap />} disabled={busy || !ready} loading={action === 'verify'} onClick={() => save(true)}>测试并保存</Button>
          </div>
        </div>
        {primary && !provider?.is_active && enabled && (
          <div className={s.primaryChoice}>
            <Checkbox checked={promote} disabled={busy} onCheckedChange={setPromote} label="将此连接设为主用" />
            <span className={s.subtle}>{`当前主用：${primary.display_name} · ${primary.model}`}</span>
          </div>
        )}
        {feedback && <Notice role={feedback.success ? 'status' : 'alert'} tone={feedback.success ? 'success' : 'danger'}>
          {feedback.message}{feedback.model && <span className={s.feedbackModel}> · {feedback.model}</span>}
        </Notice>}
      </div>
      {routeOverride && <p className={s.routeHint}>{`主对话已单独指定：${routeOverride}。可在高级设置中切回主用模型。`}</p>}
      <div className={s.advanced}>
        <button type="button" className={s.disclosure} aria-expanded={advanced} aria-controls="ai-advanced" onClick={() => setAdvanced(!advanced)}>
          <SlidersHorizontal aria-hidden /><span>高级设置</span><ChevronDown aria-hidden className={s.chevron} />
        </button>
        {advanced && <div id="ai-advanced" className={s.advancedBody}>
          {provider ? <ConnectionOptions provider={provider} model={preferred} locked={busy} onLock={onLock} onSaved={onSaved} onDeleted={onDeleted} /> : (
            <Group title="连接名称">
              <div className={s.address}>
                <Field label="显示名称" htmlFor="ai-name" optional>
                  <Input id="ai-name" value={name} maxLength={100} disabled={busy} placeholder={url?.host || tr('默认使用服务地址')}
                    onChange={event => setName(event.target.value)} />
                </Field>
                <Field label="标识" htmlFor="ai-identifier" optional>
                  <Input id="ai-identifier" value={identifier} maxLength={50} disabled={busy} placeholder="自动生成" onChange={event => setIdentifier(event.target.value)} />
                </Field>
              </div>
            </Group>
          )}
          {children}
        </div>}
      </div>
    </>
  )
}
