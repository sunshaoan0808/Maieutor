import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronDown, ExternalLink } from 'lucide-react'
import { Button, toast } from '../../ui'
import { ApiRequestError, getApiErrorMessage } from '../../services/apiClient'
import { modelRequestError } from '../../services/modelFailure'
import { getPublicSystemConfig } from '../../services/systemApi'
import { quickConnectAI, updateProvider, notifyAIProvidersUpdated, type QuickConnectResult } from '../../services/aiSettingsApi'
import { qk } from '../../app/queryClient'

const PROVIDERS = [
  ['openai', 'OpenAI'], ['claude', 'Anthropic'], ['openrouter', 'OpenRouter'],
  ['deepseek', 'DeepSeek'], ['qwen', '通义千问'], ['gemini', 'Google Gemini'],
  ['groq', 'Groq'], ['xai', 'xAI'],
] as const

export function ConnectAIPanel({ onConnected, onSkip, initialBaseUrl = '' }: {
  onConnected?: (provider: QuickConnectResult) => void
  onSkip?: () => void
  initialBaseUrl?: string
}) {
  const [apiKey, setApiKey] = useState('')
  const [baseUrl, setBaseUrl] = useState(initialBaseUrl)
  const [providerHint, setProviderHint] = useState('')
  const [advanced, setAdvanced] = useState(!!initialBaseUrl)
  const [connecting, setConnecting] = useState(false)
  const [connectRequested, setConnectRequested] = useState(false)
  const [result, setResult] = useState<QuickConnectResult | null>(null)
  const [model, setModel] = useState('')
  const [error, setError] = useState('')
  const [showProviderChoice, setShowProviderChoice] = useState(false)
  const [showMcp, setShowMcp] = useState(false)
  const guide = useQuery({ queryKey: ['public', 'system-config'], queryFn: getPublicSystemConfig, staleTime: 60_000 })
  const qc = useQueryClient()
  const revision = useRef(0)
  const handled = useRef('')
  const signature = useMemo(() => JSON.stringify([apiKey.trim(), baseUrl.trim(), providerHint]), [apiKey, baseUrl, providerHint])

  useEffect(() => {
    if (!connectRequested || !apiKey.trim() || apiKey.trim().length < 12 || result) return
    if (handled.current === signature) return
    const current = ++revision.current
    const timer = setTimeout(async () => {
      handled.current = signature
      setConnecting(true)
      setError('')
      try {
        const connected = await quickConnectAI({
          api_key: apiKey.trim(), base_url: baseUrl.trim() || undefined,
          provider_hint: providerHint || undefined,
        })
        if (current !== revision.current) return
        setResult(connected)
        setModel(connected.model)
        setApiKey('')
        setShowProviderChoice(false)
        await qc.invalidateQueries({ queryKey: qk.providers })
        notifyAIProvidersUpdated({ providerName: connected.provider_name, model: connected.model, resetChatModel: true })
      } catch (reason) {
        if (current !== revision.current) return
        if (reason instanceof ApiRequestError && reason.code === 'unknown_provider') {
          setShowProviderChoice(true)
        }
        setError(modelRequestError(reason))
      } finally {
        if (current === revision.current) setConnecting(false)
      }
    }, 600)
    return () => { clearTimeout(timer); revision.current++ }
  }, [signature, apiKey, baseUrl, providerHint, qc, result, connectRequested])

  const chooseModel = async (chosen: string) => {
    if (!result || !chosen || chosen === model) return
    try {
      await updateProvider(result.provider_name, { model: chosen })
      setModel(chosen)
      setResult(current => current ? { ...current, model: chosen } : null)
      await qc.invalidateQueries({ queryKey: qk.providers })
      notifyAIProvidersUpdated({ providerName: result.provider_name, model: chosen, resetChatModel: true })
    } catch (reason) {
      toast.error(getApiErrorMessage(reason, '切换模型失败'))
    }
  }

  const configured = guide.data
  return (
    <section aria-label="连接 AI" style={{ display: 'grid', gap: 12, maxWidth: 640 }}>
      <div>
        <strong style={{ fontSize: 17 }}>先连上一个 AI</strong>
        <div style={{ opacity: .72, fontSize: 13, marginTop: 4 }}>启问用你自己的 Key 调用模型，Key 在服务端加密保存。</div>
      </div>
      {!result ? (
        <>
          <input
            aria-label="粘贴 API Key"
            type="password"
            autoComplete="off"
            value={apiKey}
            onPaste={() => setConnectRequested(true)}
            onChange={event => { setApiKey(event.target.value); setError(''); handled.current = '' }}
            placeholder="粘贴 API Key（自动识别、检测并保存）"
            style={{ width: '100%', boxSizing: 'border-box', padding: '12px 14px', borderRadius: 10,
                     border: '1px solid var(--border, #aaa)', background: 'var(--surface, transparent)', color: 'inherit' }}
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button size="sm" disabled={connecting || !apiKey.trim()} onClick={() => {
              handled.current = ''
              setConnectRequested(true)
            }}>{connecting ? '连接中…' : '手动连接'}</Button>
          </div>
          <button type="button" onClick={() => setAdvanced(value => !value)}
                  style={{ textAlign: 'left', fontSize: 12, opacity: .8 }}>
            <ChevronDown size={13} style={{ display: 'inline', verticalAlign: 'middle' }} /> 高级：中转 Base URL / 手动选供应商
          </button>
          {(advanced || showProviderChoice) && <div style={{ display: 'grid', gap: 8 }}>
            <input aria-label="自定义 Base URL" placeholder="Base URL（可选，例如 https://example.com/v1）"
              value={baseUrl} onChange={event => { setBaseUrl(event.target.value); handled.current = '' }}
              style={{ width: '100%', boxSizing: 'border-box', padding: 9, borderRadius: 8 }} />
            <select aria-label="供应商" value={providerHint} onChange={event => { setProviderHint(event.target.value); handled.current = '' }}>
              <option value="">自动识别</option>
              {PROVIDERS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
          </div>}
          <div role="status" aria-live="polite" style={{ fontSize: 13, minHeight: 18 }}>
            {connecting ? '正在识别供应商、验证连接并获取模型…' : error || '粘贴 Key 后自动连接，无需手动保存。'}
          </div>
        </>
      ) : (
        <>
          <div role="status" style={{ fontSize: 13 }}>
            <Check size={15} style={{ display: 'inline' }} /> 已识别为 {result.display_name}　
            <Check size={15} style={{ display: 'inline' }} /> 连接成功　
            <Check size={15} style={{ display: 'inline' }} /> 找到 {result.models.length} 个模型
          </div>
          <label style={{ display: 'grid', gap: 5, fontSize: 13 }}>
            默认模型（可更换）
            <select aria-label="默认聊天模型" value={model} onChange={event => void chooseModel(event.target.value)}>
              {Array.from(new Set([model, ...result.models])).filter(Boolean).map(name =>
                <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
          <Button onClick={() => onConnected?.({ ...result, model })}>完成，问教练第一个问题</Button>
        </>
      )}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, fontSize: 12, alignItems: 'center' }}>
        {configured?.ai_setup_guide_url?.startsWith('https://') && (
          <a href={configured.ai_setup_guide_url} target="_blank" rel="noopener noreferrer"
             onClick={() => { setBaseUrl(configured.ai_setup_guide_base_url || ''); setAdvanced(true); handled.current = '' }}>
            没有 Key？去 {configured.ai_setup_guide_name || '供应商'} 获取 <ExternalLink size={12} style={{ display: 'inline' }}/>
          </a>
        )}
        <button type="button" onClick={() => setShowMcp(value => !value)}>我主要在 ChatGPT 里学（不需要 Key）</button>
        {onSkip && <button type="button" onClick={onSkip}>先跳过</button>}
      </div>
      {configured?.community_group_text && <small>交流群：{configured.community_group_text}</small>}
      {showMcp && <small>
        ① 获取启问的 MCP 公网地址；② 在 ChatGPT 插件/连接器中添加地址；③ 授权后直接在 ChatGPT 里使用启问，无需另配模型 Key。
        {configured?.mcp_public_url?.startsWith('https://') && (
          <button type="button" onClick={() => void navigator.clipboard?.writeText(configured.mcp_public_url || '')}>
            一键复制 MCP 地址
          </button>
        )}
      </small>}
    </section>
  )
}
