import { useEffect, useState, type FormEvent } from 'react'
import { Button, Confirm, Field, Input, SwitchField, toast } from '../../../ui'
import {
  deleteProvider, getModelLimits, updateModelLimits, updateProvider,
  type AIProvider, type ModelLimits, type ProviderUpdate,
} from '../../../services/aiSettingsApi'
import { getApiErrorMessage } from '../../../services/apiClient'
import { Group, settingsStyles as shared } from '../SettingsDialog'
import s from './modelConnection.module.css'

interface ConnectionOptionsProps {
  provider: AIProvider
  model: string
  locked: boolean
  onLock: (locked: boolean) => void
  onSaved: (provider: AIProvider) => void
  onDeleted: (providerName: string) => void
}

export function ConnectionOptions({ provider, model, locked, onLock, onSaved, onDeleted }: ConnectionOptionsProps) {
  const [limits, setLimits] = useState<ModelLimits | null>(null)
  const [context, setContext] = useState('')
  const [output, setOutput] = useState('')
  const [limitError, setLimitError] = useState('')
  const [dirty, setDirty] = useState(false)
  const [confirm, setConfirm] = useState<'key' | 'delete' | null>(null)
  const [savingLimits, setSavingLimits] = useState(false)

  useEffect(() => {
    let live = true
    setLimits(null)
    setDirty(false)
    setLimitError('')
    if (!model) return
    getModelLimits(provider.provider_name, model).then(result => {
      if (!live) return
      setLimits(result)
      setContext(result.max_context_tokens == null ? '' : String(result.max_context_tokens))
      setOutput(result.max_output_tokens == null ? '' : String(result.max_output_tokens))
    }).catch(err => { if (live) setLimitError(getApiErrorMessage(err, '读取当前模型参数失败')) })
    return () => { live = false }
  }, [provider.provider_name, model])

  async function update(data: ProviderUpdate) {
    onLock(true)
    try {
      onSaved(await updateProvider(provider.provider_name, data))
      toast.success('连接设置已保存')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '保存失败'))
      throw error
    } finally { onLock(false) }
  }

  async function saveLimits(event: FormEvent) {
    event.preventDefault()
    if (!limits || !model || limits.model !== model) return
    const parsedContext = context.trim() ? Number(context) : null
    const parsedOutput = output.trim() ? Number(output) : null
    if ((parsedContext != null && (!Number.isInteger(parsedContext) || parsedContext < 4000 || parsedContext > 2_000_000)) ||
        (parsedOutput != null && (!Number.isInteger(parsedOutput) || parsedOutput < 1000 || parsedOutput > 1_000_000))) {
      setLimitError('上下文需在 4000～2000000，输出上限需在 1000～1000000；留空表示按模型自动识别。')
      return
    }
    setSavingLimits(true)
    setLimitError('')
    try {
      const updated = await updateModelLimits(provider.provider_name, model, {
        max_context_tokens: parsedContext, max_output_tokens: parsedOutput,
      })
      setLimits(updated)
      setDirty(false)
      toast.success(`已保存 ${model} 的独立限制`)
    } catch (err) { setLimitError(getApiErrorMessage(err, '保存模型限制失败')) }
    finally { setSavingLimits(false) }
  }

  async function confirmChange() {
    if (confirm === 'key') {
      await update({ api_key: '' })
    } else if (confirm === 'delete') {
      onLock(true)
      try {
        await deleteProvider(provider.provider_name)
        onDeleted(provider.provider_name)
        toast.success('已删除连接')
      } catch (error) {
        toast.error(getApiErrorMessage(error, '删除失败'))
        throw error
      } finally { onLock(false) }
    }
    setConfirm(null)
  }

  return (
    <Group title="模型独立限制" desc={`仅作用于 ${model || '所选模型'}，不会影响同一连接的其他模型。`}>
      <form className={s.optionForm} onSubmit={saveLimits}>
        {!model ? <p className={s.optionNote}>请先在上方选择模型。</p> : (
          <>
            <div className={shared.grid2}>
              <Field label="上下文上限（tokens）" htmlFor="model-context-limit">
                <Input id="model-context-limit" type="number" min={4000} max={2000000} step="1"
                  disabled={locked || savingLimits || !limits || limits.model !== model}
                  placeholder={limits?.detected_context_tokens ? `自动识别：${limits.detected_context_tokens}` : '自动识别 / 默认预算'}
                  value={limits?.model === model ? context : ''} onChange={event => { setContext(event.target.value); setDirty(true) }} />
              </Field>
              <Field label="输出上限（tokens）" htmlFor="model-output-limit">
                <Input id="model-output-limit" type="number" min={1000} max={1000000} step="1"
                  disabled={locked || savingLimits || !limits || limits.model !== model}
                  placeholder={limits?.detected_output_tokens ? `自动识别：${limits.detected_output_tokens}` : '自动识别 / 默认预算'}
                  value={limits?.model === model ? output : ''} onChange={event => { setOutput(event.target.value); setDirty(true) }} />
              </Field>
            </div>
            <p className={s.optionNote}>留空优先使用模型能力数据；无法确定上限时采用保守预算。自定义上限不代表服务商一定支持。</p>
            {limitError && <p role="alert" className={s.optionError}>{limitError}</p>}
            <Button type="submit" size="sm" loading={savingLimits} disabled={locked || !dirty || !limits || limits.model !== model}>保存当前模型参数</Button>
          </>
        )}
      </form>
      <div className={s.management}>
        <SwitchField label="允许使用此连接（所有模型）" description="关闭后，该连接下的全部模型暂不可用；不会删除已保存的 Key。"
          checked={provider.enabled} disabled={locked} onCheckedChange={enabled => { void update({ enabled }).catch(() => undefined) }} />
        <div className={shared.actions}>
          {provider.api_key_masked && <Button size="sm" variant="ghost" disabled={locked} onClick={() => setConfirm('key')}>清除 Key</Button>}
          <Button size="sm" variant="danger" disabled={locked} onClick={() => setConfirm('delete')}>删除连接</Button>
        </div>
      </div>
      <Confirm open={confirm !== null} onOpenChange={open => { if (!open) setConfirm(null) }} tone="danger"
        title={confirm === 'key' ? '清除已保存的 API Key？' : `删除 ${provider.display_name}？`}
        description={confirm === 'key' ? '清除后，需要重新填写 Key 才能调用这个连接。' : '保存的 Key 和模型列表会被删除，使用它的场景将改为跟随默认供应商。'}
        confirmLabel={confirm === 'key' ? '清除 Key' : '删除'} onConfirm={confirmChange} />
    </Group>
  )
}
