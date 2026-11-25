import { useState } from 'react'
import { MoreHorizontal } from 'lucide-react'
import { Button, Dialog, Field, IconButton, Input, Menu, Notice } from '../../ui'
import { tr, trf } from '../../i18n'
import { deletePersona, getPersonaDetail, regeneratePersona, renamePersona, type CoachPersona, type PersonaDetail, type PersonaPreview } from '../../services/coachApi'
import { PersonaCheckReport } from './PersonaImportDialog'

export function PersonaActions({ persona, onChanged }: { persona: CoachPersona; onChanged: () => void }) {
  const [action, setAction] = useState<'rename' | 'check' | 'delete' | 'preview' | null>(null)
  const [name, setName] = useState(persona.name)
  const [detail, setDetail] = useState<PersonaDetail | null>(null)
  const [preview, setPreview] = useState<PersonaPreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [attempts, setAttempts] = useState(0)
  const load = async (kind: 'check' | 'preview') => {
    setAction(kind); setBusy(true); setError('')
    try {
      if (kind === 'check') setDetail(await getPersonaDetail(persona.id))
      else { setAttempts(value => value + 1); setPreview(await regeneratePersona(persona.id)); onChanged() }
    } catch { setError(tr('操作失败，请重试。')) }
    finally { setBusy(false) }
  }
  const mutate = async () => {
    setBusy(true); setError('')
    try {
      if (action === 'delete') await deletePersona(persona.id)
      else await renamePersona(persona.id, name.trim())
      onChanged(); setAction(null)
    } catch { setError(tr('操作失败，请重试。')) }
    finally { setBusy(false) }
  }
  return <>
    <Menu trigger={<IconButton label={trf('管理「{0}」', [persona.name])}><MoreHorizontal /></IconButton>} items={[
      { key: 'rename', label: tr('重命名'), onSelect: () => { setName(persona.name); setError(''); setAction('rename') } },
      { key: 'preview', label: tr('重新预览'), onSelect: () => { setAttempts(0); void load('preview') } },
      { key: 'check', label: tr('查看检查结果'), onSelect: () => void load('check') },
      { key: 'delete', label: tr('删除'), tone: 'danger', onSelect: () => { setError(''); setAction('delete') } },
    ]} />
    {action && <Dialog open onOpenChange={open => { if (!open && !busy) setAction(null) }}
      title={action === 'rename' ? tr('重命名') : action === 'delete' ? tr('删除人格') : action === 'check' ? tr('检查结果') : tr('预览人格')}
      footer={<>
        <Button variant="ghost" disabled={busy} onClick={() => setAction(null)}>{tr('关闭')}</Button>
        {(action === 'delete' || action === 'rename') &&
          <Button disabled={busy || (action === 'rename' && !name.trim())} onClick={() => void mutate()}>{action === 'delete' ? tr('确认删除') : tr('保存')}</Button>}
        {action === 'preview' && <Button disabled={busy || attempts >= 4} onClick={() => void load('preview')}>{tr('换一组')}</Button>}
      </>}>
      {error && <Notice tone="danger">{error}</Notice>}
      {busy && <p>{tr('正在处理…')}</p>}
      {action === 'delete' && <p>{persona.active
        ? tr('删除后将回到「温和前辈」。确定删除这个人格吗？') : tr('确定删除这个人格吗？')}</p>}
      {action === 'rename' && <Field label={tr('名称')} htmlFor={'rename-' + persona.id}><Input id={'rename-' + persona.id} value={name} maxLength={100} onChange={e => setName(e.target.value)} /></Field>}
      {action === 'check' && detail && <PersonaCheckReport check={detail.check_report} />}
      {action === 'preview' && preview && (preview.examples ? <>
        <p>{tr('打招呼')} · AI</p><p>{preview.examples.greeting}</p>
        <p>{tr('提醒复习')} · AI</p><p>{preview.examples.review}</p>
      </> : <Notice>{preview.status === 'rejected' ? tr('这次生成的示例不合适，已丢弃') : tr('未使用模型预览，仍然可以保存并启用。')}</Notice>)}
    </Dialog>}
  </>
}
