import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, KeyRound, Plus, Unplug } from 'lucide-react'
import { Badge, Button, Confirm, Dialog, Input, Notice, Segmented, Skeleton, toast } from '../../../ui'
import { getLocale } from '../../../i18n'
import { captureApiSession } from '../../../services/sessionScope'
import { getApiErrorMessage } from '../../../services/apiClient'
import { createPersonalToken, listPersonalTokens, revokePersonalToken,
  type PersonalTokenScope } from '../../../services/personalTokensApi'
import { formatStamp, shortDate } from '../../../lib/dates'
import { Group } from '../SettingsDialog'
import c from './connections.module.css'

const KEY = ['oauth', 'personal-tokens'] as const

export function PersonalTokensSection() {
  const en = getLocale() === 'en-US'
  const qc = useQueryClient()
  const scope = captureApiSession()
  const query = useQuery({ queryKey: [...KEY, scope.userId], queryFn: () => listPersonalTokens(scope), retry: false })
  const [name, setName] = useState('DSH')
  const [life, setLife] = useState<'0' | '30' | '90'>('90')
  const [read, setRead] = useState(true)
  const [sync, setSync] = useState(true)
  const [write, setWrite] = useState(false)
  const [creating, setCreating] = useState(false)
  const [secret, setSecret] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [revokeId, setRevokeId] = useState<number | null>(null)
  const [revoking, setRevoking] = useState(false)

  const create = async () => {
    const scopes: PersonalTokenScope[] = [...(read ? ['mnemox.read' as const] : []), ...(sync ? ['mnemox.sync' as const] : []), ...(write ? ['mnemox.write' as const] : [])]
    if (!name.trim() || scopes.length === 0) {
      toast.warning(en ? 'Enter a name and select a permission.' : '请输入备注并至少选择一项权限')
      return
    }
    setCreating(true)
    try {
      const result = await createPersonalToken(name.trim(), scopes, Number(life) as 0 | 30 | 90, scope)
      scope.assertActive()
      setSecret(result.token)
      setCopied(false)
      await qc.invalidateQueries({ queryKey: KEY })
    } catch (error) {
      toast.error(getApiErrorMessage(error, en ? 'Could not create token' : '创建令牌失败'))
    } finally { setCreating(false) }
  }
  const revoke = async () => {
    if (revokeId === null) return
    setRevoking(true)
    try {
      await revokePersonalToken(revokeId, scope)
      await qc.invalidateQueries({ queryKey: KEY })
      toast.success(en ? 'Token revoked' : '令牌已撤销')
    } catch (error) {
      toast.error(getApiErrorMessage(error, en ? 'Could not revoke token' : '撤销令牌失败'))
      throw error
    } finally { setRevoking(false) }
  }
  const copyOnce = async () => {
    if (!secret || copied) return
    try {
      await navigator.clipboard.writeText(secret)
      setCopied(true)
      toast.success(en ? 'Copied. Save it now.' : '已复制，请立即妥善保存')
    } catch { toast.error(en ? 'Copy failed. Select the token manually.' : '复制失败，请手动选中令牌') }
  }

  return (
    <Group title={en ? 'Connection tokens (MCP clients)' : '连接令牌（通用 MCP 客户端）'}
      desc={en ? 'For DSH and other clients that accept an Authorization header. The full token is shown only once. Revoke it at any time.' : '适用于 DSH 等支持 Authorization 请求头的 MCP 客户端。完整令牌只显示一次，可随时撤销。'}>
      <div className={c.tokenForm}>
        <label htmlFor="mx-personal-name">{en ? 'Label' : '备注'}</label>
        <Input id="mx-personal-name" value={name} maxLength={100} onChange={e => setName(e.target.value)} placeholder="Desktop DSH" />
        <span className={c.tokenLabel}>{en ? 'Permissions' : '权限范围'}</span>
        <div className={c.tokenChoices} role="group" aria-label={en ? 'Permissions' : '权限范围'}>
          <label><input type="checkbox" checked={read} onChange={e => setRead(e.target.checked)} />{en ? 'Read learning status' : '读取学习状态'}</label>
          <label><input type="checkbox" checked={sync} onChange={e => setSync(e.target.checked)} />{en ? 'Sync completed conversations' : '同步完整对话'}</label>
          <label><input type="checkbox" checked={write} onChange={e => setWrite(e.target.checked)} />{en ? 'Import Anki, mistakes and roadmap drafts' : '导入 Anki、错题和路线草案'}</label>
        </div>
        <span className={c.tokenLabel}>{en ? 'Expires' : '有效期'}</span>
        <Segmented ariaLabel={en ? 'Token expiry' : '令牌有效期'} value={life} onChange={v => setLife(v as '0' | '30' | '90')}
          options={[{ value: '30', label: en ? '30 days' : '30 天' }, { value: '90', label: en ? '90 days' : '90 天' }, { value: '0', label: en ? 'Never' : '永不过期' }]} />
        <Button icon={<Plus />} loading={creating} disabled={!!secret || !read && !sync && !write} onClick={() => void create()}>{en ? 'Create token' : '创建连接令牌'}</Button>
      </div>
      {query.isPending && <Skeleton height={50} />}
      {query.isError && <Notice tone="danger" title={en ? 'Could not load tokens' : '读取令牌失败'} actions={<Button size="sm" onClick={() => void query.refetch()}>{en ? 'Retry' : '重试'}</Button>}>{getApiErrorMessage(query.error, en ? 'Try again' : '请稍后重试')}</Notice>}
      {!!query.data?.tokens.length && <ul className={c.tokenList}>
        {query.data.tokens.map(row => <li key={row.id} className={c.tokenRow}>
          <div className={c.tokenInfo}>
            <strong><KeyRound size={14} /> {row.name} <code>{row.token_hint}…</code></strong>
            <span>{row.scopes.map(s => s === 'mnemox.read' ? (en ? 'Read' : '只读') : s === 'mnemox.write' ? (en ? 'Import' : '导入') : (en ? 'Sync' : '同步')).join(' · ')} · {en ? 'Created' : '创建'} {shortDate(row.created_at)} · {en ? 'Last used' : '最近使用'} {formatStamp(row.last_used_at)}</span>
            <span>{en ? 'Expiry' : '到期'} {row.expires_at ? shortDate(row.expires_at) : (en ? 'Never' : '永不过期')}</span>
          </div>
          <div className={c.tokenActions}>
            <Badge>{row.status === 'active' ? (en ? 'Active' : '有效') : row.status === 'expired' ? (en ? 'Expired' : '已过期') : (en ? 'Revoked' : '已撤销')}</Badge>
            {row.status === 'active' && <Button size="sm" variant="danger" icon={<Unplug />} disabled={revoking} onClick={() => setRevokeId(row.id)}>{en ? 'Revoke' : '撤销'}</Button>}
          </div>
        </li>)}
      </ul>}
      <div className={c.tokenHelp}>{en ? 'Setup: deploy Mnemox; create and save the token; configure your DSH plugin with the MCP URL above. Disable conversation sync in the DSH plugin when you do not want future conversations uploaded.' : '三步接入：部署启问 → 创建并保存令牌 → 在 DSH 插件配置上方 MCP 地址。若不希望上传后续对话，请关闭 DSH 插件内的对话同步选项。'}</div>
      <Dialog open={secret !== null} onOpenChange={() => { /* Explicit acknowledgement only; avoid losing a once-only secret by accident. */ }} title={en ? 'Save your token now' : '请立即保存连接令牌'}
        description={en ? 'This token cannot be viewed again after you confirm. Never share it.' : '确认后无法再次查看完整令牌。请勿向他人泄露。'}
        footer={<><Button icon={<Copy />} disabled={copied} onClick={() => void copyOnce()}>{copied ? (en ? 'Copied' : '已复制') : (en ? 'Copy once' : '复制一次')}</Button><Button variant="primary" onClick={() => { setSecret(null); setCopied(false) }}>{en ? "I've saved it" : '已保存'}</Button></>}>
        <code className={c.tokenSecret}>{secret}</code>
      </Dialog>
      <Confirm open={revokeId !== null} onOpenChange={v => { if (!v) setRevokeId(null) }} title={en ? 'Revoke this token?' : '确定撤销此令牌？'}
        description={en ? 'This client will lose access immediately. Existing learning data is retained.' : '客户端将立即失去访问权限，已经合法同步的学习数据不会自动删除。'}
        confirmLabel={en ? 'Revoke' : '撤销令牌'} tone="danger" onConfirm={revoke} />
    </Group>
  )
}
