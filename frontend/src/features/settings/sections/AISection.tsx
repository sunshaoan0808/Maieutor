import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import {
  Badge,
  Button,
  Field,
  Input,
  Notice,
  Select,
  SwitchField,
  toast,
} from '../../../ui'
import {
  getAllProviders,
  getRagSettings,
  getRoutingSettings,
  getSearchSettings,
  notifyAIProvidersUpdated,
  reindexAllRagMaterials,
  setStoredWebSearchMode,
  testRagEmbedding,
  testSearchSettings,
  updateRagSettings,
  updateRoutingSetting,
  updateSearchSettings,
  type AIProvider,
  type SearchSettings,
  type WebSearchMode,
} from '../../../services/aiSettingsApi'
import { AIIssuePanel } from '../../aiIssues/AIIssuePanel'
import { captureApiSession } from '../../../services/sessionScope'
import { modelFailureMessage, modelRequestError } from '../../../services/modelFailure'
import { getApiErrorMessage } from '../../../services/apiClient'
import { getCoachPrivacy, updateCoachPrivacy } from '../../../services/conversationApi'
import { localeTag, tr } from '../../../i18n'
import { getProviderModels, getSelectableChatProviders } from '../../coach/chatModelOptions'
import { ModelConnection } from './ModelConnection'
import { ToolRouterPanel } from './ToolRouterPanel'
import a from './modelConnection.module.css'
import { qk } from '../../../app/queryClient'
import { Group, Row, Rows, settingsStyles as s } from '../SettingsDialog'

const WEB_MODES: Array<{ value: WebSearchMode; label: string }> = [
  { value: 'auto', label: '自动（Tavily 优先，失败后兜底）' },
  { value: 'tavily', label: 'Tavily 优先' },
  { value: 'provider_hosted', label: 'OpenAI 内置搜索（按次计费）' },
  { value: 'app_search', label: '后端检索后注入' },
  { value: 'grok_summary', label: 'Grok 先搜索总结' },
  { value: 'local_fallback', label: 'DuckDuckGo / Bing' },
]

const NEW_CONNECTION = '@new'
const routingKey = ['ai-settings', 'routing'] as const

export function AISection({ focusIssues = false }: { focusIssues?: boolean }) {
  const connectionHeading = useRef<HTMLHeadingElement>(null)
  const qc = useQueryClient()
  const providers = useQuery({ queryKey: qk.providers, queryFn: getAllProviders })
  const routing = useQuery({ queryKey: routingKey, queryFn: getRoutingSettings })
  const [editing, setEditing] = useState<string | null>(null)
  const [locked, setLocked] = useState(false)
  const [savingRoute, setSavingRoute] = useState<string | null>(null)
  const list = providers.data ?? []
  const configured = getSelectableChatProviders(list).filter(p => !p.requires_key_confirmation)
  const primary = configured.find(p => p.is_active && p.model)
  const fallback = primary ?? configured[0] ?? list.find(p => p.is_active) ?? list[0]
  const current = editing === NEW_CONNECTION ? undefined : list.find(p => p.provider_name === editing) ?? fallback
  const chatRoute = routing.data?.find(r => r.scenario === 'chat_main')
  const pinned = list.find(p => p.provider_name === chatRoute?.provider_name)
  const routeOverride = chatRoute?.provider_name
    ? [pinned?.display_name || chatRoute.provider_name, chatRoute.model || pinned?.model].filter(Boolean).join(' · ')
    : chatRoute?.model || undefined

  function saved(provider: AIProvider) {
    qc.setQueryData<AIProvider[]>(qk.providers, (previous = []) => {
      const others = previous.map(p => p.provider_name === provider.provider_name ? provider
        : provider.is_active && p.is_active ? { ...p, is_active: false } : p)
      return others.some(p => p.provider_name === provider.provider_name) ? others : [...others, provider]
    })
    setEditing(provider.provider_name)
    notifyAIProvidersUpdated({ providerName: provider.provider_name, model: provider.model, availableModels: provider.available_models })
    void qc.invalidateQueries({ queryKey: qk.providers })
    void qc.invalidateQueries({ queryKey: ['ai-issues', captureApiSession().userId] })
  }
  function deleted(name: string) {
    qc.setQueryData<AIProvider[]>(qk.providers, (previous = []) => previous.filter(p => p.provider_name !== name))
    setEditing(null)
    notifyAIProvidersUpdated({ resetChatModel: true })
    void qc.invalidateQueries({ queryKey: qk.providers })
    void qc.invalidateQueries({ queryKey: routingKey })
  }
  async function setRoute(scenario: string, providerName?: string | null, model?: string | null) {
    setSavingRoute(scenario)
    try {
      await updateRoutingSetting(scenario, providerName, model)
      await qc.invalidateQueries({ queryKey: routingKey })
      notifyAIProvidersUpdated()
    } catch (error) {
      toast.error(getApiErrorMessage(error, '保存失败'))
    } finally {
      setSavingRoute(null)
    }
  }

  const issuePanel = <AIIssuePanel autoFocus={focusIssues} checkingDisabled={locked || !providers.data}
    onCheckSettings={providerName => {
      if (providerName && list.some(provider => provider.provider_name === providerName)) setEditing(providerName)
      connectionHeading.current?.focus()
    }} />

  if (providers.isPending) return <div className={a.workspace}>{issuePanel}<div className={a.loading} role="status">正在读取模型配置…</div></div>
  if (!providers.data) return <div className={a.workspace}>{issuePanel}<Notice tone="danger" title="没能读取模型配置" actions={
    <Button size="sm" onClick={() => void providers.refetch()}>重试</Button>
  }>{getApiErrorMessage(providers.error, '请确认本地服务已启动')}</Notice></div>

  const connections = list.filter(p => p.api_key_masked)
  const presets = list.filter(p => !p.api_key_masked)
  const choices = (items: AIProvider[]) => items.map(p => ({
    value: p.provider_name, label: p.display_name,
    hint: !p.enabled ? tr('已停用') : p === primary ? tr('主用连接') : p.model || undefined,
  }))
  return (
    <div className={a.workspace}>
      {issuePanel}
      <div className={a.connectionHead}>
        <h3 tabIndex={-1} ref={connectionHeading}>模型连接</h3>
        <div className={a.picker}>
          <Select ariaLabel="模型连接" size="sm" disabled={locked} value={current?.provider_name ?? NEW_CONNECTION} onValueChange={setEditing}
            groups={[
              ...(connections.length ? [{ label: '已保存的连接', options: choices(connections) }] : []),
              ...(presets.length ? [{ label: '待配置的连接', options: choices(presets) }] : []),
              ...(!current ? [{ label: '自定义', options: [{ value: NEW_CONNECTION, label: '新连接' }] }] : []),
            ]} />
          {current && <Button size="sm" variant="ghost" icon={<Plus />} disabled={locked} onClick={() => setEditing(NEW_CONNECTION)}>新建</Button>}
        </div>
      </div>
      <ModelConnection key={current?.provider_name ?? NEW_CONNECTION} provider={current} primary={primary}
        locked={locked} onLock={setLocked} onSaved={saved} onDeleted={deleted} routeOverride={routeOverride}>
        <Group title="按场景指定模型" desc="各场景默认跟随主用模型，可为个别任务单独指定。">
          {routing.isError && <Notice tone="warning" actions={<Button size="sm" onClick={() => void routing.refetch()}>重试</Button>}>未能读取场景路由</Notice>}
          <Rows>
            {(routing.data ?? []).map(r => {
              const prov = list.find(p => p.provider_name === r.provider_name)
              const models = [...new Set([...(prov ? getProviderModels(prov) : []), ...(r.model ? [r.model] : [])])]
              const options = r.provider_name && !configured.some(p => p.provider_name === r.provider_name)
                ? [{ value: r.provider_name, label: prov?.display_name || r.provider_name, disabled: true }] : []
              return (
                <div key={r.scenario} className={s.routeRow}>
                  <span className={s.routeLabel}>{r.label}</span>
                  <Select size="sm" ariaLabel={`${r.label}使用的供应商`} disabled={savingRoute !== null}
                    value={r.provider_name ?? '__active__'}
                    onValueChange={value => void setRoute(r.scenario, value === '__active__' ? null : value, null)}
                    options={[{ value: '__active__', label: '跟随主用模型' }, ...options, ...configured.map(p => ({ value: p.provider_name, label: p.display_name }))]} />
                  <Select size="sm" ariaLabel={`${r.label}使用的模型`} disabled={(!r.provider_name && !r.model) || savingRoute !== null}
                    value={r.model ?? '__provider_default__'}
                    onValueChange={value => void setRoute(r.scenario, r.provider_name, value === '__provider_default__' ? null : value)}
                    options={[{ value: '__provider_default__', label: r.provider_name ? tr('连接默认模型') : tr('跟随主用模型') }, ...models.map(m => ({ value: m, label: m }))]} />
                </div>
              )
            })}
          </Rows>
        </Group>
        <CoachToolPrivacyGroup />
        <WebSearchGroup />
        <RagGroup />
      </ModelConnection>
      <ToolRouterPanel providers={configured} />
    </div>
  )
}

/* ---------------------------------------------------------------------------
   Coach recall and bounded tools
--------------------------------------------------------------------------- */
function CoachToolPrivacyGroup() {
  const english = localeTag() === 'en-US'
  const client = useQueryClient()
  const query = useQuery({ queryKey: ['coach', 'privacy'], queryFn: getCoachPrivacy })
  const [enabled, setEnabled] = useState(true)
  const [rounds, setRounds] = useState('30')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!query.data) return
    setEnabled(query.data.cross_conversation_enabled)
    setRounds(String(query.data.max_tool_rounds))
  }, [query.data])

  const save = async (nextEnabled = enabled, nextRounds = rounds) => {
    const count = Number(nextRounds)
    if (!Number.isInteger(count) || count < 1 || count > 30) {
      toast.warning(english ? 'Tool rounds must be between 1 and 30' : '工具轮数需为 1–30 的整数')
      return
    }
    setBusy(true)
    try {
      await updateCoachPrivacy({ cross_conversation_enabled: nextEnabled, max_tool_rounds: count })
      await client.invalidateQueries({ queryKey: ['coach', 'privacy'] })
      toast.success(english ? 'Coach preferences saved' : '教练设置已保存')
    } catch (error) {
      toast.error(getApiErrorMessage(error, english ? 'Failed to save' : '保存失败'))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Group
      title={english ? 'Coach memory and tools' : '教练记忆与工具'}
      desc={english
        ? 'Control cross-chat recall and tool steps. Context is summarized near 80% usage; your source messages remain saved.'
        : '控制跨对话引用和工具查询轮数。上下文使用到约 80% 会整理较早内容，原始聊天记录仍保留。'}
    >
      <Rows>
        <SwitchField
          label={english ? 'Let the coach refer to my other conversations' : '允许教练参考我的其他对话'}
          description={english ? 'On by default. Disable to limit reads to this conversation.' : '默认开启。关闭后，跨对话搜索和原文读取都会被服务端限制。'}
          checked={enabled}
          disabled={busy || query.isLoading}
          onCheckedChange={v => { setEnabled(v); void save(v, rounds) }}
        />
        <Row label={english ? 'Maximum tool rounds' : '单轮最多工具查询次数'}
          hint={english ? '1–30 rounds, default 30. Final response is tool-free.' : '1–30，默认 30。触达上限后直接回答，不再调用工具。'}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Input inputMode="numeric" value={rounds} onChange={e => setRounds(e.target.value)}
              aria-label={english ? 'Tool rounds' : '工具查询轮数'} style={{ width: 100 }} />
            <Button variant="ghost" size="sm" loading={busy} onClick={() => void save()}>
              {english ? 'Save' : '保存'}
            </Button>
          </div>
        </Row>
        <Row label={english ? 'Default context budget' : '上下文默认上限'}
          hint={english ? '258,000 tokens, capped by actual model limit' : '258,000 tokens，模型有更低硬上限时自动降至模型上限。'}>
          <span>258k</span>
        </Row>
        <Row label={english ? 'Default output ceiling' : '输出默认上限'}
          hint={english ? '128,000 token ceiling, not a target; capped by remaining room' : '128,000 tokens 是上限而非目标长度，受模型能力和剩余窗口限制。'}>
          <span>128k</span>
        </Row>
      </Rows>
    </Group>
  )
}

/* ---------------------------------------------------------------------------
   Web search
--------------------------------------------------------------------------- */
function WebSearchGroup() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['ai-settings', 'search'], queryFn: getSearchSettings })
  const [draft, setDraft] = useState<Partial<SearchSettings> & { tavily_api_key?: string }>({})
  const [busy, setBusy] = useState<'save' | 'test' | null>(null)
  const [testMsg, setTestMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const cur = useMemo(() => ({ ...(q.data ?? {}), ...draft }) as SearchSettings & { tavily_api_key?: string }, [q.data, draft])
  if (!q.data) return null
  const set = (p: Partial<SearchSettings> & { tavily_api_key?: string }) => setDraft(d => ({ ...d, ...p }))
  const save = async () => {
    setBusy('save')
    try {
      const { tavily_api_key, ...rest } = draft
      await updateSearchSettings({ ...rest, ...(tavily_api_key?.trim() ? { tavily_api_key: tavily_api_key.trim() } : {}) })
      if (draft.default_mode) setStoredWebSearchMode(draft.default_mode)
      setDraft({})
      await qc.invalidateQueries({ queryKey: ['ai-settings', 'search'] })
      toast.success('联网搜索设置已保存')
    } catch (e) {
      toast.error(getApiErrorMessage(e, '保存失败'))
    } finally {
      setBusy(null)
    }
  }
  const test = async () => {
    setBusy('test')
    try {
      const r = await testSearchSettings({ tavily_api_key: draft.tavily_api_key?.trim() || undefined })
      setTestMsg({ ok: r.success, text: r.success ? tr('连接测试通过。') : modelFailureMessage(r.code, r.message, r.upstream_status) })
    } catch (e) {
      setTestMsg({ ok: false, text: modelRequestError(e) })
    } finally {
      setBusy(null)
    }
  }
  return (
    <Group title="联网搜索" desc="是否检索由模型自行决定；发生搜索时才会调用外部服务。">
      <Rows>
        <div className={s.row}>
          <div className={s.rowText} style={{ flex: 1 }}>
            <SwitchField label="允许教练联网搜索" description="默认开启。关闭后教练不会发起任何网页搜索。" checked={cur.coach_web_search_enabled} onCheckedChange={v => set({ coach_web_search_enabled: v })} />
          </div>
        </div>
        <Row label="默认方式">
          <div className={a.searchMode}>
            <Select ariaLabel="默认联网方式" value={cur.default_mode} onValueChange={v => set({ default_mode: v as WebSearchMode })} options={WEB_MODES} />
          </div>
        </Row>
        <div className={s.row}>
          <div className={s.stack} style={{ flex: 1 }}>
            <Field label="Tavily API Key" htmlFor="tavily-key" optional hint={cur.tavily_api_key_masked ? `已保存：${cur.tavily_api_key_masked}。留空表示不修改。` : '没有 Key 时会自动使用 DuckDuckGo / Bing。'}>
              <Input id="tavily-key" type="password" autoComplete="off" value={draft.tavily_api_key ?? ''} onChange={e => set({ tavily_api_key: e.target.value })} />
            </Field>
            <div className={s.grid2}>
              <Field label="搜索深度">
                <Select ariaLabel="搜索深度" value={cur.tavily_search_depth} onValueChange={v => set({ tavily_search_depth: v as 'basic' | 'advanced' })} options={[{ value: 'basic', label: '标准' }, { value: 'advanced', label: '深入' }]} />
              </Field>
              <Field label="结果数量" htmlFor="tavily-n">
                <Input id="tavily-n" type="number" min={1} max={10} value={cur.tavily_max_results} onChange={e => set({ tavily_max_results: Math.max(1, Math.min(10, Number(e.target.value) || 1)) })} />
              </Field>
            </div>
            <SwitchField label="失败时使用兜底搜索" checked={cur.fallback_enabled} onCheckedChange={v => set({ fallback_enabled: v })} />
          </div>
        </div>
      </Rows>
      {testMsg && (
        <Notice tone={testMsg.ok ? 'success' : 'danger'} className={s.testResult} role="status">
          {testMsg.text}
        </Notice>
      )}
      <div className={s.actions} style={{ marginTop: 12 }}>
        <Button variant="primary" loading={busy === 'save'} disabled={Object.keys(draft).length === 0} onClick={() => void save()}>
          保存联网设置
        </Button>
        <Button loading={busy === 'test'} onClick={() => void test()}>
          测试搜索
        </Button>
      </div>
    </Group>
  )
}

/* ---------------------------------------------------------------------------
   RAG embedding
--------------------------------------------------------------------------- */
function RagGroup() {
  const q = useQuery({ queryKey: ['rag', 'settings'], queryFn: getRagSettings, retry: false })
  const qc = useQueryClient()
  const [key, setKey] = useState('')
  const [url, setUrl] = useState('')
  const [model, setModel] = useState('')
  const [busy, setBusy] = useState<'save' | 'test' | 'reindex' | null>(null)
  useEffect(() => {
    if (!q.data) return
    setUrl(q.data.base_url)
    setModel(q.data.model)
  }, [q.data])
  if (q.isError || !q.data) return null
  const d = q.data
  const summary = d.projection_summary
  const run = async (kind: 'save' | 'test' | 'reindex') => {
    setBusy(kind)
    try {
      if (kind === 'save') {
        const r = await updateRagSettings({ ...(key.trim() ? { api_key: key.trim() } : {}), base_url: url.trim(), model: model.trim() })
        setKey('')
        toast.success(r.message || '检索设置已保存', r.requires_reindex ? { description: '嵌入模型变了，建议重建索引。' } : undefined)
      } else if (kind === 'test') {
        const r = await testRagEmbedding()
        if (r.success) toast.success(tr('连接测试通过。'))
        else toast.error(modelFailureMessage(r.code, r.message, r.upstream_status))
      } else {
        const r = await reindexAllRagMaterials()
        toast.success(r.message || `已重建 ${r.materials_indexed} 份资料的索引`)
      }
      await qc.invalidateQueries({ queryKey: ['rag', 'settings'] })
    } catch (e) {
      toast.error(kind === 'test' ? modelRequestError(e) : getApiErrorMessage(e, '操作失败'))
    } finally {
      setBusy(null)
    }
  }
  return (
    <Group title="资料检索（Embedding）" desc="用于语义检索你上传的资料。没有配置或服务不可用时，会自动退回关键词检索，不影响使用。">
      <Rows>
        <Row
          label={d.fallback_active ? '当前使用关键词检索' : d.embedding_enabled ? '语义检索已启用' : '未启用语义检索'}
          hint={summary ? `已索引 ${summary.ready}/${summary.total} 份资料 · ${d.total_chunks} 个片段${summary.failed ? ` · ${summary.failed} 份失败` : ''}` : `${d.total_chunks} 个片段`}
        >
          <Badge tone={d.fallback_active ? 'warning' : d.embedding_enabled ? 'success' : 'neutral'}>{d.fallback_active ? '关键词回退' : d.embedding_enabled ? '正常' : '未配置'}</Badge>
        </Row>
        <div className={s.row}>
          <div className={s.stack} style={{ flex: 1 }}>
            <Field label="Embedding API Key" htmlFor="rag-key" optional hint={d.api_key_masked ? `已保存：${d.api_key_masked}` : undefined}>
              <Input id="rag-key" type="password" autoComplete="off" value={key} onChange={e => setKey(e.target.value)} />
            </Field>
            <div className={s.grid2}>
              <Field label="Base URL" htmlFor="rag-url">
                <Input id="rag-url" value={url} onChange={e => setUrl(e.target.value)} />
              </Field>
              <Field label="模型" htmlFor="rag-model">
                <Input id="rag-model" value={model} onChange={e => setModel(e.target.value)} />
              </Field>
            </div>
          </div>
        </div>
      </Rows>
      <div className={s.actions} style={{ marginTop: 12 }}>
        <Button variant="primary" loading={busy === 'save'} onClick={() => void run('save')}>
          保存
        </Button>
        <Button loading={busy === 'test'} onClick={() => void run('test')}>
          测试连接
        </Button>
        <Button variant="ghost" loading={busy === 'reindex'} onClick={() => void run('reindex')}>
          重建全部索引
        </Button>
      </div>
    </Group>
  )
}
