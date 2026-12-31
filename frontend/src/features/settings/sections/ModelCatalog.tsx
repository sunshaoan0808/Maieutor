import { useEffect, useRef, useState } from 'react'
import { ChevronDown, ListFilter, Play, Plus, RefreshCw, RotateCcw, SlidersHorizontal } from 'lucide-react'
import { tr, trf } from '../../../i18n'
import { getModelLimits, type ModelLimits, type ModelStatusSummary } from '../../../services/aiSettingsApi'
import { getApiErrorMessage } from '../../../services/apiClient'
import { Badge, Button, Checkbox, Field, IconButton, Input } from '../../../ui'
import { formatDefaultSourceLabel, formatTokenLimit, lookupModelDefaults } from './modelDefaults'
import s from './modelConnection.module.css'

export interface ModelLimitValues {
  max_context_tokens: number | null
  max_output_tokens: number | null
}

interface ModelCatalogProps {
  providerName?: string
  catalog: string[] | null
  selected: string[]
  onChange: (models: string[]) => void
  onFetch: () => void
  onTest: (model: string) => void
  canConnect: boolean
  busy: boolean
  fetching: boolean
  testing: string | null
  highlightedModel?: string | null
  highlightNonce?: number
  modelTestStatus?: Record<string, 'passed' | 'failed'>
  modelStatuses?: Record<string, ModelStatusSummary>
  modelLimits?: Record<string, ModelLimitValues>
  onSaveModelLimits?: (model: string, values: ModelLimitValues) => Promise<ModelLimits | null>
}

export function ModelCatalog({
  providerName,
  catalog,
  selected,
  onChange,
  onFetch,
  onTest,
  canConnect,
  busy,
  fetching,
  testing,
  highlightedModel,
  highlightNonce = 0,
  modelTestStatus,
  modelStatuses,
  modelLimits,
  onSaveModelLimits,
}: ModelCatalogProps) {
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(40)
  const [expandedModel, setExpandedModel] = useState<string | null>(null)
  const rowRefs = useRef<Record<string, HTMLLIElement | null>>({})
  const testButtonRefs = useRef<Record<string, HTMLButtonElement | null>>({})

  const term = query.trim()
  const baseOptions = [...new Set([...(catalog ?? []), ...selected])]
  const options = highlightedModel && !baseOptions.includes(highlightedModel)
    ? [highlightedModel, ...baseOptions]
    : baseOptions
  const visible = options.filter(id => id.toLowerCase().includes(term.toLowerCase()))
  const highlightedIndex = highlightedModel ? visible.indexOf(highlightedModel) : -1
  const effectiveLimit = highlightedIndex >= limit ? highlightedIndex + 10 : limit
  const chosen = new Set(selected)
  const checkedCount = visible.filter(id => chosen.has(id)).length
  const canAdd = Boolean(term) && !/\s/.test(term) && !options.includes(term)

  useEffect(() => {
    if (!highlightedModel || !highlightNonce) return
    setQuery('')
    const frame = window.requestAnimationFrame(() => {
      const row = rowRefs.current[highlightedModel]
      if (row && typeof row.scrollIntoView === 'function') {
        row.scrollIntoView({ behavior: 'smooth', block: 'center' })
      }
      const btn = testButtonRefs.current[highlightedModel]
      if (btn && !btn.disabled) {
        btn.focus({ preventScroll: true })
      }
    })
    return () => window.cancelAnimationFrame(frame)
  }, [highlightedModel, highlightNonce])

  function toggle(id: string, checked: boolean) {
    onChange(checked ? [...new Set([...selected, id])] : selected.filter(item => item !== id))
  }
  function addTyped() {
    if (!canAdd) return
    toggle(term, true)
    setQuery('')
    setLimit(40)
  }

  return (
    <section className={s.catalog} aria-labelledby="ai-catalog-title">
      <div className={s.heading}>
        <div className={s.titleLine}>
          <h3 id="ai-catalog-title">可用模型</h3>
          {selected.length > 0 && <span className={s.subtle}>{`已选 ${selected.length} 个`}</span>}
        </div>
        <Button size="sm" icon={<RefreshCw />} loading={fetching} disabled={busy || !canConnect} onClick={onFetch}>获取模型</Button>
      </div>
      <div className={s.searchLine}>
        <Input id="ai-model-filter" aria-label="搜索或输入模型 ID" placeholder="搜索或输入模型 ID" prefix={<ListFilter />}
          autoComplete="off" spellCheck={false} value={query} disabled={busy}
          onChange={e => { setQuery(e.target.value); setLimit(40) }}
          onKeyDown={e => { if (e.key === 'Enter' && !visible.length && !e.nativeEvent.isComposing) { e.preventDefault(); addTyped() } }} />
        {canAdd && <Button size="sm" icon={<Plus />} disabled={busy} onClick={addTyped}>添加此 ID</Button>}
      </div>
      {visible.length > 0 ? (
        <div className={s.modelList}>
          {catalog != null && visible.length > 1 && (
            <div className={s.bulk}>
              <Checkbox label={term ? '选择筛选结果' : '全选'} disabled={busy}
                checked={checkedCount === visible.length} indeterminate={checkedCount > 0 && checkedCount < visible.length}
                onCheckedChange={checked => {
                  const matches = new Set(visible)
                  onChange(checked ? [...new Set([...selected, ...visible])] : selected.filter(id => !matches.has(id)))
                }} />
            </div>
          )}
          <ul className={s.modelItems} aria-label="模型列表">
            {visible.slice(0, effectiveLimit).map(id => {
              const preset = lookupModelDefaults(id)
              const saved = modelLimits?.[id]
              const hasCustom = saved?.max_context_tokens != null || saved?.max_output_tokens != null
              const effectiveContext = saved?.max_context_tokens ?? preset.contextWindow
              const effectiveOutput = saved?.max_output_tokens ?? preset.maxOutput
              const isExpanded = expandedModel === id
              const testStatus = modelTestStatus?.[id]
              const persistedStatus = modelStatuses?.[id]
              const isPersistedUnavailable = persistedStatus?.status === 'unavailable'
              const missingFromCatalog = !isPersistedUnavailable && catalog !== null && catalog.length > 1 && !catalog.includes(id)
              const isUnavailable = testStatus !== 'passed' && (
                testStatus === 'failed' || isPersistedUnavailable || missingFromCatalog
              )
              const unavailableHint = missingFromCatalog || persistedStatus?.reason === 'upstream_missing'
                ? tr('上游服务商当前未返回该模型，可能已下线或不再支持；可点击右侧测试重新验证')
                : tr('该模型最近一次调用或测试不可用；可点击右侧测试重新验证')
              const isHighlighted = Boolean(highlightedModel && highlightedModel === id && testStatus !== 'passed')
              const rowStatus = isHighlighted
                ? 'issue'
                : (testStatus ?? (isUnavailable ? 'unavailable' : undefined))

              return (
                <li
                  key={id}
                  ref={node => { rowRefs.current[id] = node }}
                  className={s.modelRow}
                  data-highlighted={isHighlighted || undefined}
                  data-status={rowStatus}
                  data-unavailable={isUnavailable || undefined}
                  data-expanded={isExpanded || undefined}
                >
                  <div className={s.modelRowHead}>
                    <Checkbox
                      checked={chosen.has(id)}
                      disabled={busy}
                      onCheckedChange={checked => toggle(id, checked)}
                      label={
                        <span className={s.modelIdWrap}>
                          <span className={s.modelId} title={isUnavailable ? unavailableHint : id}>{id}</span>
                          {isHighlighted && <Badge tone="danger">{tr('当前异常')}</Badge>}
                          {!isHighlighted && testStatus === 'passed' && <Badge tone="success">{tr('测试正常')}</Badge>}
                          {!isHighlighted && testStatus === 'failed' && <Badge tone="danger">{tr('测试失败')}</Badge>}
                          {!isHighlighted && !testStatus && isUnavailable && (
                            <Badge tone="neutral" title={unavailableHint}>{tr('不可用')}</Badge>
                          )}
                        </span>
                      }
                    />
                    <div className={s.modelRowActions}>
                      {onSaveModelLimits && (
                        <button
                          type="button"
                          className={s.limitToggle}
                          data-expanded={isExpanded || undefined}
                          data-custom={hasCustom || undefined}
                          aria-expanded={isExpanded}
                          aria-label={trf('配置 {0} 参数', [id])}
                          title={trf('上下文 {0} / 输出 {1}（点击展开配置）', [formatTokenLimit(effectiveContext), formatTokenLimit(effectiveOutput)])}
                          disabled={busy}
                          onClick={() => setExpandedModel(cur => (cur === id ? null : id))}
                        >
                          <SlidersHorizontal size={12} aria-hidden />
                          <span>{`${formatTokenLimit(effectiveContext)} / ${formatTokenLimit(effectiveOutput)}`}</span>
                          <ChevronDown size={12} className={s.limitChevron} aria-hidden />
                        </button>
                      )}
                      {isHighlighted ? (
                        <Button
                          ref={node => { testButtonRefs.current[id] = node }}
                          size="sm"
                          variant="secondary"
                          icon={testing === id ? <RefreshCw className={s.spin} /> : <Play />}
                          aria-label={`测试 ${id}`}
                          disabled={busy || !canConnect}
                          onClick={() => onTest(id)}
                        >
                          {tr('测试')}
                        </Button>
                      ) : (
                        <IconButton
                          ref={node => { testButtonRefs.current[id] = node }}
                          size="sm"
                          label={`测试 ${id}`}
                          disabled={busy || !canConnect}
                          onClick={() => onTest(id)}
                        >
                          {testing === id ? <RefreshCw className={s.spin} /> : <Play />}
                        </IconButton>
                      )}
                    </div>
                  </div>
                  {isExpanded && onSaveModelLimits && (
                    <ModelLimitSubpanel
                      providerName={providerName}
                      modelId={id}
                      initialValues={saved}
                      busy={busy}
                      onSave={onSaveModelLimits}
                    />
                  )}
                </li>
              )
            })}
            {visible.length > effectiveLimit && <li className={s.more}><Button size="sm" variant="ghost" onClick={() => setLimit(effectiveLimit + 40)}>显示更多</Button></li>}
          </ul>
        </div>
      ) : (
        <p className={s.empty}>
          {term ? '没有匹配的模型，可以添加完整的模型 ID。' : catalog == null
            ? tr('获取服务商的模型列表，或直接输入模型 ID。') : tr('服务商未返回模型，请输入模型 ID 手动添加。')}
        </p>
      )}
    </section>
  )
}

interface ModelLimitSubpanelProps {
  providerName?: string
  modelId: string
  initialValues?: ModelLimitValues
  busy: boolean
  onSave: (model: string, values: ModelLimitValues) => Promise<ModelLimits | null>
}

function ModelLimitSubpanel({ providerName, modelId, initialValues, busy, onSave }: ModelLimitSubpanelProps) {
  const preset = lookupModelDefaults(modelId)
  const [serverLimits, setServerLimits] = useState<ModelLimits | null>(null)
  const [loading, setLoading] = useState(Boolean(providerName))
  const [context, setContext] = useState(initialValues?.max_context_tokens != null ? String(initialValues.max_context_tokens) : '')
  const [output, setOutput] = useState(initialValues?.max_output_tokens != null ? String(initialValues.max_output_tokens) : '')
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let live = true
    setError('')
    setDirty(false)
    if (!providerName) {
      setServerLimits(null)
      setLoading(false)
      setContext(initialValues?.max_context_tokens != null ? String(initialValues.max_context_tokens) : '')
      setOutput(initialValues?.max_output_tokens != null ? String(initialValues.max_output_tokens) : '')
      return
    }
    setLoading(true)
    getModelLimits(providerName, modelId)
      .then(result => {
        if (!live) return
        setServerLimits(result)
        setContext(result.max_context_tokens == null ? '' : String(result.max_context_tokens))
        setOutput(result.max_output_tokens == null ? '' : String(result.max_output_tokens))
      })
      .catch(err => {
        if (live) setError(getApiErrorMessage(err, '读取模型参数失败'))
      })
      .finally(() => {
        if (live) setLoading(false)
      })
    return () => { live = false }
  }, [providerName, modelId])

  const defaultContext = serverLimits?.detected_context_tokens ?? preset.contextWindow
  const defaultOutput = serverLimits?.detected_output_tokens ?? preset.maxOutput
  const observedFromServer = serverLimits && (serverLimits.context_source === 'vendor' || serverLimits.context_source === 'learned'
    || serverLimits.output_source === 'vendor' || serverLimits.output_source === 'learned')
  const defaultLabel = observedFromServer ? tr('服务商实测默认') : tr(formatDefaultSourceLabel(preset.source))
  const hasSavedCustom = (serverLimits?.max_context_tokens ?? initialValues?.max_context_tokens) != null
    || (serverLimits?.max_output_tokens ?? initialValues?.max_output_tokens) != null

  async function commit(nextContext: number | null, nextOutput: number | null) {
    if ((nextContext != null && (!Number.isInteger(nextContext) || nextContext < 4000 || nextContext > 2_000_000)) ||
        (nextOutput != null && (!Number.isInteger(nextOutput) || nextOutput < 1000 || nextOutput > 1_000_000))) {
      setError(tr('上下文窗口需在 4,000～2,000,000，最大输出需在 1,000～1,000,000；留空表示使用默认配置。'))
      return
    }
    if (nextContext != null && nextOutput != null && nextOutput > nextContext) {
      setError(tr('最大输出上限不能大于上下文窗口。'))
      return
    }
    setSaving(true)
    setError('')
    try {
      const updated = await onSave(modelId, {
        max_context_tokens: nextContext,
        max_output_tokens: nextOutput,
      })
      if (updated) {
        setServerLimits(updated)
        setContext(updated.max_context_tokens == null ? '' : String(updated.max_context_tokens))
        setOutput(updated.max_output_tokens == null ? '' : String(updated.max_output_tokens))
      } else {
        setContext(nextContext == null ? '' : String(nextContext))
        setOutput(nextOutput == null ? '' : String(nextOutput))
      }
      setDirty(false)
    } catch (err) {
      setError(getApiErrorMessage(err, '保存模型参数失败'))
    } finally {
      setSaving(false)
    }
  }

  function handleSave() {
    const parsedContext = context.trim() ? Number(context) : null
    const parsedOutput = output.trim() ? Number(output) : null
    void commit(parsedContext, parsedOutput)
  }

  function handleResetDefault() {
    if (!hasSavedCustom) {
      setContext('')
      setOutput('')
      setDirty(false)
      setError('')
      return
    }
    void commit(null, null)
  }

  const inputDisabled = busy || saving || loading
  const safeId = modelId.replace(/[^a-zA-Z0-9_-]/g, '_')

  return (
    <div className={s.modelSubpanel} role="region" aria-label={trf('{0} 上下文与输出配置', [modelId])}>
      <div className={s.subpanelGrid}>
        <Field label="上下文窗口（tokens）" htmlFor={`sub-ctx-${safeId}`}>
          <Input
            id={`sub-ctx-${safeId}`}
            type="number"
            min={4000}
            max={2000000}
            step="1"
            disabled={inputDisabled}
            placeholder={`${tr('默认')}：${defaultContext.toLocaleString()} (${formatTokenLimit(defaultContext)})`}
            value={context}
            onChange={e => { setContext(e.target.value); setDirty(true); setError('') }}
            onKeyDown={e => { if (!e.nativeEvent.isComposing && e.keyCode !== 229 && e.key === 'Enter' && dirty && !inputDisabled) { e.preventDefault(); handleSave() } }}
          />
        </Field>
        <Field label="最大输出上限（tokens）" htmlFor={`sub-out-${safeId}`}>
          <Input
            id={`sub-out-${safeId}`}
            type="number"
            min={1000}
            max={1000000}
            step="1"
            disabled={inputDisabled}
            placeholder={`${tr('默认')}：${defaultOutput.toLocaleString()} (${formatTokenLimit(defaultOutput)})`}
            value={output}
            onChange={e => { setOutput(e.target.value); setDirty(true); setError('') }}
            onKeyDown={e => { if (!e.nativeEvent.isComposing && e.keyCode !== 229 && e.key === 'Enter' && dirty && !inputDisabled) { e.preventDefault(); handleSave() } }}
          />
        </Field>
      </div>
      <div className={s.subpanelFoot}>
        <p className={s.subpanelNote}>
          {`${defaultLabel}：${formatTokenLimit(defaultContext)} 上下文 / ${formatTokenLimit(defaultOutput)} 输出。留空即沿用默认，自定义后仅对当前模型生效。`}
        </p>
        <div className={s.subpanelActions}>
          {(hasSavedCustom || context.trim() !== '' || output.trim() !== '') && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              icon={<RotateCcw />}
              disabled={inputDisabled}
              onClick={handleResetDefault}
            >
              {tr('恢复默认')}
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            variant="secondary"
            loading={saving}
            disabled={inputDisabled || !dirty}
            onClick={handleSave}
          >
            {providerName ? tr('保存模型配置') : tr('暂存配置')}
          </Button>
        </div>
      </div>
      {error && <p role="alert" className={s.optionError}>{error}</p>}
    </div>
  )
}
