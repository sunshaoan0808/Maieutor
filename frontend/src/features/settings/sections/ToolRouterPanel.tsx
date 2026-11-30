import { useEffect, useState } from 'react'
import { KeyRound } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { Badge, Button, Field, Input, Notice, SwitchField, toast } from '../../../ui'
import {
  getToolRouterSettings, testToolRouterSettings, updateToolRouterSettings,
} from '../../../services/aiSettingsApi'
import { getApiErrorMessage } from '../../../services/apiClient'
import { tr, trf } from '../../../i18n'
import { Group, Rows, settingsStyles as shared } from '../SettingsDialog'
import { modelFailureMessage, modelRequestError } from '../../../services/modelFailure'
import s from './modelConnection.module.css'

const JEV_PRESETS = [
  {
    key: 'openrouter',
    label: 'OpenRouter（推荐）',
    url: 'https://openrouter.ai/api/v1',
    model: 'jev-latest',
  },
  {
    key: 'typesafe',
    label: 'TypeSafe 官方',
    url: 'https://api.typesafe.ai/v1',
    model: 'jev-latest',
  },
] as const

const DEFAULT_JEV_URL = JEV_PRESETS[0].url
const DEFAULT_JEV_MODEL = 'jev-latest'

function parseHttpUrl(value: string): URL | null {
  try {
    const parsed = new URL(value.trim())
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed : null
  } catch {
    return null
  }
}

export function ToolRouterPanel() {
  const query = useQuery({ queryKey: ['ai-settings', 'tool-router'], queryFn: getToolRouterSettings })
  const [enabled, setEnabled] = useState(false)
  const [baseUrl, setBaseUrl] = useState<string>(DEFAULT_JEV_URL)
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState(DEFAULT_JEV_MODEL)
  const [urlTouched, setUrlTouched] = useState(false)
  const [busy, setBusy] = useState<'save' | 'test' | null>(null)
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null)

  useEffect(() => {
    if (!query.data) return
    setEnabled(query.data.enabled)
    setBaseUrl(query.data.base_url || DEFAULT_JEV_URL)
    setModel(query.data.model || DEFAULT_JEV_MODEL)
    setApiKey('')
  }, [query.data])

  const savedUrl = query.data?.base_url?.trim() ?? ''
  const savedKeyMasked = query.data?.api_key_masked ?? ''
  const hasSavedKey = Boolean(query.data?.has_api_key || savedKeyMasked)
  const parsedUrl = parseHttpUrl(baseUrl)
  const savedParsedUrl = savedUrl ? parseHttpUrl(savedUrl) : null
  const originChanged = Boolean(hasSavedKey && savedParsedUrl && parsedUrl && parsedUrl.origin !== savedParsedUrl.origin)
  const hasEffectiveKey = Boolean(apiKey.trim() || (hasSavedKey && !originChanged))

  async function save() {
    const trimmedUrl = baseUrl.trim()
    const trimmedModel = model.trim()
    const trimmedKey = apiKey.trim()
    if (enabled) {
      if (!parseHttpUrl(trimmedUrl)) {
        setUrlTouched(true)
        setFeedback({ ok: false, text: tr('请输入完整的 JEV Base URL（HTTP 或 HTTPS 地址）。') })
        return
      }
      if (!hasEffectiveKey) {
        setFeedback({ ok: false, text: originChanged ? tr('服务地址已更换，请输入该地址对应的 API Key。') : tr('启用前请输入 JEV 的 API Key。') })
        return
      }
      if (!trimmedModel) {
        setFeedback({ ok: false, text: tr('启用前请填写 JEV 模型 ID。') })
        return
      }
    }
    setBusy('save')
    setFeedback(null)
    try {
      const result = await updateToolRouterSettings({
        enabled,
        base_url: trimmedUrl ? trimmedUrl : null,
        ...(trimmedKey ? { api_key: trimmedKey } : {}),
        model: trimmedModel || null,
      })
      setEnabled(result.enabled)
      setApiKey('')
      toast.success(result.enabled ? tr('JEV 智能路由已启用') : tr('JEV 智能路由已关闭'))
      await query.refetch()
    } catch (cause) {
      setFeedback({ ok: false, text: getApiErrorMessage(cause, tr('保存 JEV 路由失败')) })
    } finally {
      setBusy(null)
    }
  }

  async function testConnection() {
    const trimmedUrl = baseUrl.trim()
    const trimmedModel = model.trim() || DEFAULT_JEV_MODEL
    const trimmedKey = apiKey.trim()
    if (!parseHttpUrl(trimmedUrl)) {
      setUrlTouched(true)
      setFeedback({ ok: false, text: tr('请输入完整的 JEV Base URL（HTTP 或 HTTPS 地址）。') })
      return
    }
    if (!hasEffectiveKey) {
      setFeedback({ ok: false, text: originChanged ? tr('服务地址已更换，请输入该地址对应的 API Key。') : tr('测试前请输入 JEV 的 API Key。') })
      return
    }
    setBusy('test')
    setFeedback(null)
    try {
      const result = await testToolRouterSettings({
        base_url: trimmedUrl,
        ...(trimmedKey ? { api_key: trimmedKey } : {}),
        model: trimmedModel,
      })
      setFeedback({
        ok: result.success,
        text: result.success
          ? (result.message || tr('连接测试通过。'))
          : modelFailureMessage(result.code, result.message, result.upstream_status),
      })
    } catch (cause) {
      setFeedback({ ok: false, text: modelRequestError(cause) })
    } finally {
      setBusy(null)
    }
  }

  const disabled = busy !== null || query.isPending || query.isError

  return (
    <Group
      title={
        <span className={s.toolRouterHeading}>
          <span>{tr('JEV 智能路由')}</span>
          <Badge tone={query.data?.enabled ? 'success' : 'neutral'}>
            {query.data?.enabled ? tr('已启用') : tr('未启用')}
          </Badge>
        </span>
      }
      desc={tr('可选。由 TypeSafe JEV 决策模型预先判断是否自动检索资料及调用工具；不启用时直接由主模型决策，回答和工具执行始终由主模型负责。')}
    >
      {query.isError && (
        <Notice tone="warning" actions={<Button size="sm" onClick={() => void query.refetch()}>{tr('重试')}</Button>}>
          {tr('JEV 设置暂时无法读取')}
        </Notice>
      )}
      <Rows>
        <div className={shared.row}>
          <div className={shared.rowText} style={{ flex: 1 }}>
            <SwitchField
              label={tr('启用 JEV 路由')}
              checked={enabled}
              disabled={disabled}
              onCheckedChange={next => {
                setEnabled(next)
                setFeedback(null)
              }}
              description={tr('默认关闭。启用后仅发送当前消息前 1800 字给 JEV 做意图判断；不会发送主模型 Key，JEV 也不会执行工具。')}
            />
          </div>
        </div>
        {enabled && (
          <div className={shared.row}>
            <div className={s.toolRouterForm}>
              <div className={s.toolRouterMeta}>
                <div className={s.presetRow} aria-label={tr('JEV 常用接入地址')}>
                  <span className={s.presetLabel}>{tr('快捷填入')}</span>
                  {JEV_PRESETS.map(preset => (
                    <button
                      key={preset.key}
                      type="button"
                      className={baseUrl.trim() === preset.url ? `${s.presetChip} ${s.presetChipActive}` : s.presetChip}
                      disabled={busy !== null}
                      onClick={() => {
                        setBaseUrl(preset.url)
                        if (!model.trim()) setModel(preset.model)
                        setFeedback(null)
                      }}
                    >
                      {tr(preset.label)}
                    </button>
                  ))}
                </div>
                <p className={s.toolRouterProtocol}>
                  {tr('协议：TypeSafe System One / Decisions API（自动请求 /systemone，也支持直接填写 /api/alpha/decisions）')}
                </p>
              </div>

              <div className={s.toolRouterInputs}>
                <Field
                  label="Base URL"
                  htmlFor="jev-base-url"
                  error={urlTouched && baseUrl.trim() && !parsedUrl ? tr('请输入完整的 HTTP 或 HTTPS 地址') : undefined}
                >
                  <Input
                    id="jev-base-url"
                    type="url"
                    spellCheck={false}
                    autoComplete="off"
                    value={baseUrl}
                    disabled={busy !== null}
                    placeholder={DEFAULT_JEV_URL}
                    onBlur={() => setUrlTouched(true)}
                    onChange={e => {
                      setBaseUrl(e.target.value)
                      setFeedback(null)
                    }}
                  />
                </Field>
                <Field label={tr('JEV 模型 ID')} htmlFor="jev-model-id">
                  <Input
                    id="jev-model-id"
                    spellCheck={false}
                    value={model}
                    disabled={busy !== null}
                    onChange={e => {
                      setModel(e.target.value)
                      setFeedback(null)
                    }}
                    placeholder={DEFAULT_JEV_MODEL}
                    maxLength={255}
                  />
                </Field>
              </div>

              <Field
                label="API Key"
                htmlFor="jev-api-key"
                hint={originChanged
                  ? tr('服务地址已更换，请输入该地址对应的 API Key。')
                  : hasSavedKey
                    ? trf('已保存：{0}。留空表示沿用当前 Key。', [savedKeyMasked])
                    : tr('填写 OpenRouter API Key（sk-or-...）或 TypeSafe API Key。')}
              >
                <Input
                  id="jev-api-key"
                  type="password"
                  autoComplete="new-password"
                  spellCheck={false}
                  prefix={<KeyRound />}
                  value={apiKey}
                  disabled={busy !== null}
                  placeholder={hasSavedKey && !originChanged ? trf('已保存 {0}，留空沿用', [savedKeyMasked]) : tr('输入 JEV API Key')}
                  onChange={e => {
                    setApiKey(e.target.value)
                    setFeedback(null)
                  }}
                />
              </Field>
            </div>
          </div>
        )}
      </Rows>

      <p className={s.toolRouterHint}>
        {tr('失败或结果不确定时最多重试 2 次，随后保留原有自动检索及主模型工具调用流程。已指定的资料、用户明确要求的检索始终保留。JEV 不会替代主模型。')}
      </p>

      {feedback && (
        <Notice tone={feedback.ok ? 'success' : 'danger'} className={shared.testResult} role={feedback.ok ? 'status' : 'alert'}>
          {feedback.text}
        </Notice>
      )}

      <div className={shared.actions} style={{ marginTop: 12 }}>
        <Button size="sm" variant="primary" loading={busy === 'save'} disabled={disabled} onClick={() => void save()}>
          {tr('保存 JEV 路由设置')}
        </Button>
        {enabled && (
          <Button size="sm" loading={busy === 'test'} disabled={disabled} onClick={() => void testConnection()}>
            {tr('测试 JEV 连接')}
          </Button>
        )}
      </div>
    </Group>
  )
}
