import { useState } from 'react'
import { Button, Confirm, SwitchField, toast } from '../../../ui'
import {
  deleteProvider, updateProvider,
  type AIProvider, type ProviderUpdate,
} from '../../../services/aiSettingsApi'
import { getApiErrorMessage } from '../../../services/apiClient'
import { Group, Row, Rows, settingsStyles as shared } from '../SettingsDialog'

interface ConnectionOptionsProps {
  provider: AIProvider
  locked: boolean
  onLock: (locked: boolean) => void
  onSaved: (provider: AIProvider) => void
  onDeleted: (providerName: string) => void
}

export function ConnectionOptions({
  provider,
  locked,
  onLock,
  onSaved,
  onDeleted,
}: ConnectionOptionsProps) {
  const [confirm, setConfirm] = useState<'key' | 'delete' | null>(null)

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
    <Group title="连接管理">
      <Rows>
        <div className={shared.row}>
          <div className={shared.rowText} style={{ flex: 1 }}>
            <SwitchField
              label="允许使用此连接（所有模型）"
              description="关闭后，该连接下的全部模型暂不可用；不会删除已保存的 Key。"
              checked={provider.enabled}
              disabled={locked}
              onCheckedChange={enabled => { void update({ enabled }).catch(() => undefined) }}
            />
          </div>
        </div>
        <Row label="凭据与连接" hint="清除 Key 后需重新填写；删除连接会移除保存的 Key 和模型列表。">
          {provider.api_key_masked && <Button size="sm" variant="ghost" disabled={locked} onClick={() => setConfirm('key')}>清除 Key</Button>}
          <Button size="sm" variant="danger" disabled={locked} onClick={() => setConfirm('delete')}>删除连接</Button>
        </Row>
      </Rows>
      <Confirm open={confirm !== null} onOpenChange={open => { if (!open) setConfirm(null) }} tone="danger"
        title={confirm === 'key' ? '清除已保存的 API Key？' : `删除 ${provider.display_name}？`}
        description={confirm === 'key' ? '清除后，需要重新填写 Key 才能调用这个连接。' : '保存的 Key 和模型列表会被删除，使用它的场景将改为跟随默认供应商。'}
        confirmLabel={confirm === 'key' ? '清除 Key' : '删除'} onConfirm={confirmChange} />
    </Group>
  )
}
