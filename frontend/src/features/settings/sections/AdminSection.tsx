import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { MoreHorizontal } from 'lucide-react'
import { Badge, Button, Confirm, Dialog, Field, Input, Menu, Notice, Segmented, toast } from '../../../ui'
import { adminApi, type AdminUser, type RegistrationMode } from '../../../services/adminApi'
import { getApiErrorMessage } from '../../../services/apiClient'
import { useAuthStore } from '../../../stores/authStore'
import { tr, trf } from '../../../i18n'
import { formatStamp } from '../../../lib/dates'
import { Group, Row, Rows } from '../SettingsDialog'

const MODES: Array<{ value: RegistrationMode; label: string }> = [
  { value: 'open', label: '开放注册' },
  { value: 'invite', label: '仅限邀请' },
  { value: 'closed', label: '关闭注册' },
]
const INVITE_STATES: Record<string, string> = {
  active: '有效', used_up: '已用完', expired: '已过期', revoked: '已撤销',
}
const ACTION_NAMES: Record<string, string> = {
  user_registered: '用户注册', user_created_by_admin: '新建用户',
  reset_link_created: '生成重置链接', password_changed: '修改密码',
  password_reset: '重置密码', registration_mode_changed: '注册方式已修改',
  invite_created: '生成邀请码', invite_revoked: '撤销邀请码',
  user_enabled: '恢复账号', user_disabled: '停用账号',
  admin_granted: '设为管理员', admin_revoked: '取消管理员',
}

export function AdminSection() {
  const currentUserId = useAuthStore(st => st.user?.id)
  const client = useQueryClient()
  const settings = useQuery({ queryKey: ['admin', 'settings'], queryFn: adminApi.settings })
  const invites = useQuery({ queryKey: ['admin', 'invites'], queryFn: adminApi.invites })
  const [search, setSearch] = useState('')
  const users = useQuery({ queryKey: ['admin', 'users', search], queryFn: () => adminApi.users(search), staleTime: 15_000 })
  const events = useQuery({ queryKey: ['admin', 'events'], queryFn: adminApi.events })
  const [newInvite, setNewInvite] = useState(false)
  const [newUser, setNewUser] = useState(false)
  const [inviteNote, setInviteNote] = useState('')
  const [uses, setUses] = useState('1')
  const [days, setDays] = useState('7')
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [secret, setSecret] = useState<{ title: string; url: string; expiresAt: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<AdminUser | null>(null)
  const [adminPassword, setAdminPassword] = useState('')
  const [deleting, setDeleting] = useState(false)
  const [deletionError, setDeletionError] = useState('')
  const [pendingUserChange, setPendingUserChange] = useState<{
    user: AdminUser
    body: { is_admin?: boolean; is_active?: boolean }
    verb: string
    danger: boolean
  } | null>(null)
  const [revokeInviteId, setRevokeInviteId] = useState<number | null>(null)

  const closeDelete = () => {
    setDeleteTarget(null)
    setAdminPassword('')
    setDeletionError('')
  }

  const permanentlyDeleteUser = async () => {
    if (!deleteTarget || deleteTarget.id === currentUserId || !adminPassword) return
    setDeleting(true)
    setDeletionError('')
    try {
      await adminApi.deleteUser(deleteTarget.id, adminPassword)
      toast.success(tr('账号已停用，数据清理正在进行。'))
      closeDelete()
      refresh()
    } catch (error) {
      setDeletionError(getApiErrorMessage(error, '无法提交删除请求'))
    } finally { setDeleting(false) }
  }


  const refresh = () => {
    void client.invalidateQueries({ queryKey: ['admin'] })
    void client.invalidateQueries({ queryKey: ['system', 'public-config'] })
  }
  const failure = (error: unknown) => toast.error(getApiErrorMessage(error, '操作失败'))

  const saveMode = async (mode: RegistrationMode) => {
    try {
      await adminApi.saveSettings(mode)
      toast.success(tr('已保存'))
      refresh()
    } catch (error) { failure(error) }
  }

  const makeInvite = async () => {
    setBusy(true)
    try {
      const result = await adminApi.createInvite({
        note: inviteNote, max_uses: Number(uses), expires_in_days: Number(days),
      })
      setNewInvite(false)
      setSecret({
        title: '邀请码只显示这一次，关掉后就看不到了。',
        url: window.location.origin + '/login?invite=' + encodeURIComponent(result.code),
        expiresAt: result.invite.expires_at,
      })
      refresh()
    } catch (error) { failure(error) }
    finally { setBusy(false) }
  }

  const createUser = async () => {
    setBusy(true)
    try {
      const result = await adminApi.createUser(name.trim(), email.trim())
      setNewUser(false)
      setName('')
      setEmail('')
      setSecret({
        title: '账号已创建。把下面的链接发给对方，用来设置密码。',
        url: window.location.origin + '/reset-password?token=' + encodeURIComponent(result.token),
        expiresAt: result.expires_at,
      })
      refresh()
    } catch (error) { failure(error) }
    finally { setBusy(false) }
  }

  const reset = async (user: AdminUser) => {
    try {
      const result = await adminApi.resetLink(user.id)
      setSecret({
        title: trf('把这个链接发给 {0}，对方打开后可以设置新密码。链接只能用一次。', [user.username]),
        url: window.location.origin + '/reset-password?token=' + encodeURIComponent(result.token),
        expiresAt: result.expires_at,
      })
      refresh()
    } catch (error) { failure(error) }
  }

  const requestUserChange = (user: AdminUser, body: { is_admin?: boolean; is_active?: boolean }) => {
    const verb = body.is_active === false ? '停用' : body.is_active === true ? '恢复' :
      body.is_admin === true ? '设为管理员' : '取消管理员'
    const danger = body.is_active === false || body.is_admin === false
    setPendingUserChange({ user, body, verb, danger })
  }

  const confirmUserChange = async () => {
    if (!pendingUserChange) return
    try {
      await adminApi.changeUser(pendingUserChange.user.id, pendingUserChange.body)
      toast.success(tr('已保存'))
      refresh()
    } catch (error) {
      failure(error)
      throw error
    }
  }

  const confirmRevokeInvite = async () => {
    if (revokeInviteId === null) return
    try {
      await adminApi.revokeInvite(revokeInviteId)
      toast.success(tr('已撤销'))
      refresh()
    } catch (error) {
      failure(error)
      throw error
    }
  }

  return (
    <>
      <Group title={tr('注册方式')} desc={tr('控制是否允许新用户创建账号。')}>
        {settings.data ? (
          <>
            <Segmented
              value={settings.data.registration_mode}
              onChange={mode => void saveMode(mode)}
              options={MODES.map(x => ({ ...x, label: tr(x.label) }))}
            />
            {settings.data.registration_mode_source === 'env' && (
              <p style={{ marginTop: 8, fontSize: 12, color: 'var(--mx-text-3)' }}>
                {tr('当前使用的是环境变量 REGISTRATION_MODE 的设置；在这里修改后，以这里为准。')}
              </p>
            )}
          </>
        ) : settings.isError ? <Notice tone="danger">{tr('无法读取注册设置')}</Notice> : <p>{tr('正在加载…')}</p>}
      </Group>

      <Group title={tr('邮件')}>
        <Rows>
          <Row label={tr('邮件服务')} hint={settings.data?.email_enabled
            ? trf('已配置（{0}）', [settings.data?.smtp_host || ''])
            : tr('未配置：在 .env 里设置 SMTP_HOST、SMTP_FROM 等，然后重启。')}>
            <Badge>{tr(settings.data?.email_enabled ? '已配置' : '未配置')}</Badge>
          </Row>
          <Row label={tr('站点地址 PUBLIC_BASE_URL')}
            hint={tr(settings.data?.public_base_url_set
              ? '已设置。邮件中的链接从这里生成。'
              : '未设置：邮件里的链接需要它。')}>
            <Badge>{tr(settings.data?.public_base_url_set ? '已设置' : '未设置')}</Badge>
          </Row>
          <Row label={tr('发送测试邮件')} hint={tr('向当前管理员邮箱发送测试邮件。')}>
            <Button size="sm" disabled={!settings.data?.email_enabled} onClick={() => {
              void adminApi.emailTest().then(out => toast.success(trf('测试邮件已发送到 {0}', [out.email]))).catch(failure)
            }}>{tr('发送测试邮件')}</Button>
          </Row>
        </Rows>
      </Group>

      <Group title={tr('邀请码')} desc={tr('邀请码只在生成时显示一次；之后只显示末四位。')}>
        <Rows>
          <Row label={tr('生成邀请码')}>
            <Button size="sm" onClick={() => setNewInvite(true)}>{tr('生成邀请码')}</Button>
          </Row>
          {invites.data?.map(invite => (
            <Row key={invite.id} label={<span>{invite.note || tr('邀请码')} ····{invite.code_hint}</span>}
              hint={`${invite.used_count}/${invite.max_uses} · ${tr('到期时间')} ${formatStamp(invite.expires_at)}`}>
              <Badge>{tr(INVITE_STATES[invite.status] || invite.status)}</Badge>
              {invite.status === 'active' && <Button size="sm" variant="ghost" onClick={() => setRevokeInviteId(invite.id)}>{tr('撤销')}</Button>}
            </Row>
          ))}
          {invites.isError && <Notice tone="danger">{tr('无法加载邀请码')}</Notice>}
        </Rows>
      </Group>

      <Group title={tr('用户')} desc={tr('账号权限由服务器验证，无法停用或降级自己。')}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
          <Input placeholder={tr('搜索用户名或邮箱')} aria-label={tr('搜索用户名或邮箱')} value={search} onChange={e => setSearch(e.target.value)} />
          <Button size="sm" onClick={() => setNewUser(true)}>{tr('新建用户')}</Button>
        </div>
        <Rows>
          {users.data?.items.map(user => (
            <Row
              key={user.id}
              label={<span>{user.username} {user.is_admin && <Badge>{tr('管理员')}</Badge>} {!user.is_active && <Badge tone="danger">{tr('已停用')}</Badge>}</span>}
              hint={<span>{user.email} · {tr('注册时间')} {user.created_at ? formatStamp(user.created_at) : '—'} · {tr('最近登录')} {user.last_login_at ? formatStamp(user.last_login_at) : tr('从未登录')}</span>}
            >
              <Menu trigger={<Button size="sm" aria-label={tr('用户操作')} icon={<MoreHorizontal />}>{tr('操作')}</Button>} items={[
                { key: 'reset', label: tr('生成重置密码链接'), onSelect: () => void reset(user) },
                { key: 'admin', label: tr(user.is_admin ? '取消管理员' : '设为管理员'), disabled: user.id === currentUserId && user.is_admin,
                  onSelect: () => requestUserChange(user, { is_admin: !user.is_admin }) },
                { key: 'active', label: tr(user.is_active ? '停用账号' : '恢复账号'), disabled: user.id === currentUserId,
                  onSelect: () => requestUserChange(user, { is_active: !user.is_active }) },
                { key: 'delete', label: tr('删除账号'), disabled: user.id === currentUserId,
                  onSelect: () => { setDeleteTarget(user); setAdminPassword(''); setDeletionError('') } },
              ]} />
            </Row>
          ))}
          {users.data?.items.length === 0 && <p>{tr('没有找到用户')}</p>}
          {users.isError && <Notice tone="danger">{tr('无法加载用户列表')}</Notice>}
        </Rows>
      </Group>

      <Group title={tr('最近操作')}>
        <Rows>
          {events.data?.map(event => (
            <Row key={event.id} label={tr(ACTION_NAMES[event.action] || event.action)}
              hint={`${event.actor_username || tr('服务器命令行')} · ${event.target_username || ''}`}>
              <time>{event.created_at ? formatStamp(event.created_at) : ''}</time>
            </Row>
          ))}
          {events.isError && <Notice tone="danger">{tr('无法加载最近操作')}</Notice>}
        </Rows>
      </Group>

      <Confirm
        open={pendingUserChange !== null}
        onOpenChange={value => !value && setPendingUserChange(null)}
        tone={pendingUserChange?.danger ? 'danger' : 'default'}
        title={pendingUserChange ? tr(pendingUserChange.verb) : ''}
        description={pendingUserChange
          ? trf('确定对 {0} 执行「{1}」操作？', [pendingUserChange.user.username, tr(pendingUserChange.verb)])
          : undefined}
        confirmLabel={pendingUserChange ? tr(pendingUserChange.verb) : tr('确认')}
        cancelLabel={tr('取消')}
        onConfirm={confirmUserChange}
      />

      <Confirm
        open={revokeInviteId !== null}
        onOpenChange={value => !value && setRevokeInviteId(null)}
        tone="danger"
        title={tr('撤销邀请码')}
        description={tr('撤销后这个邀请码就不能再用了。')}
        confirmLabel={tr('撤销')}
        cancelLabel={tr('取消')}
        onConfirm={confirmRevokeInvite}
      />

      <Dialog open={deleteTarget !== null} onOpenChange={value => !value && closeDelete()}
        title={tr('删除账号')}
        description={trf('将永久删除 {0} 的账号和全部数据，无法恢复。', [deleteTarget?.username || ''])}
        footer={<>
          <Button onClick={closeDelete}>{tr('取消')}</Button>
          <Button variant="danger" loading={deleting} disabled={!adminPassword}
            onClick={() => void permanentlyDeleteUser()}>{tr('永久删除')}</Button>
        </>}>
        <div style={{ display: 'grid', gap: 12 }}>
          <Notice tone="warning">{tr('账号会立即停用，在线数据的分阶段清理可能需要时间。')}</Notice>
          <Field label={tr('你的密码')} htmlFor="admin-delete-password">
            <Input id="admin-delete-password" type="password" autoComplete="current-password"
              value={adminPassword} onChange={e => setAdminPassword(e.target.value)} />
          </Field>
          {deletionError && <Notice tone="danger" role="alert">{deletionError}</Notice>}
        </div>
      </Dialog>
      <Dialog open={newInvite} onOpenChange={setNewInvite} title={tr('生成邀请码')}
        footer={<><Button onClick={() => setNewInvite(false)}>{tr('取消')}</Button>
          <Button variant="primary" loading={busy} onClick={() => void makeInvite()}>{tr('生成')}</Button></>}>
        <div style={{ display: 'grid', gap: 12 }}>
          <Field label={tr('备注（可选）')} htmlFor="invite-note"><Input id="invite-note" maxLength={100} value={inviteNote} onChange={e => setInviteNote(e.target.value)} /></Field>
          <Field label={tr('可用次数')} htmlFor="invite-uses"><Input id="invite-uses" type="number" min={1} max={100} value={uses} onChange={e => setUses(e.target.value)} /></Field>
          <Field label={tr('有效期（天）')} htmlFor="invite-days"><Input id="invite-days" type="number" min={1} max={90} value={days} onChange={e => setDays(e.target.value)} /></Field>
        </div>
      </Dialog>

      <Dialog open={newUser} onOpenChange={setNewUser} title={tr('新建用户')}
        footer={<><Button onClick={() => setNewUser(false)}>{tr('取消')}</Button>
          <Button variant="primary" loading={busy} onClick={() => void createUser()}>{tr('创建')}</Button></>}>
        <div style={{ display: 'grid', gap: 12 }}>
          <Field label={tr('用户名')} htmlFor="admin-new-name"><Input id="admin-new-name" value={name} onChange={e => setName(e.target.value)} /></Field>
          <Field label={tr('邮箱')} htmlFor="admin-new-email"><Input id="admin-new-email" type="email" value={email} onChange={e => setEmail(e.target.value)} /></Field>
        </div>
      </Dialog>

      <Dialog open={secret !== null} onOpenChange={value => !value && setSecret(null)}
        title={tr('一次性链接')} description={tr(secret?.title || '')}
        footer={<Button variant="primary" onClick={() => setSecret(null)}>{tr('完成')}</Button>}>
        <div style={{ display: 'grid', gap: 12 }}>
          <code style={{ overflowWrap: 'anywhere', padding: 12, border: '1px solid var(--mx-border)' }}>{secret?.url}</code>
          <p>{tr('有效期至')} {secret?.expiresAt ? formatStamp(secret.expiresAt) : ''}</p>
          <Button onClick={() => {
            if (!secret) return
            void navigator.clipboard.writeText(secret.url).then(() => toast.success(tr('已复制'))).catch(failure)
          }}>{tr('复制链接')}</Button>
          <Notice tone="warning">{tr('请妥善保存：关闭后将无法再次查看这一令牌。')}</Notice>
        </div>
      </Dialog>
    </>
  )
}
