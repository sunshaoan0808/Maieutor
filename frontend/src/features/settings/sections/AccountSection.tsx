import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Confirm, Dialog, Field, Input, Notice, toast } from '../../../ui'
import { useAuthStore } from '../../../stores/authStore'
import { changePassword, changeEmail, sendVerificationEmail, cancelPendingEmail, getMe } from '../../../services/authApi'
import { clearSavedLogin } from '../../../services/desktopAuth'
import { getApiErrorMessage } from '../../../services/apiClient'
import { formatStamp } from '../../../lib/dates'
import { tr, trf } from '../../../i18n'
import { usePublicConfig } from '../../../app/useSourceCodeUrl'
import { accountApi } from '../../../services/accountApi'
import { purgeDeletedAccountLocalData } from '../../../services/accountDeletion'
import { Group, Row, Rows } from '../SettingsDialog'

export function AccountSection() {
  const navigate = useNavigate()
  const user = useAuthStore(st => st.user)
  const publicConfig = usePublicConfig()
  const emailEnabled = publicConfig.data?.email_enabled === true
  const logout = useAuthStore(st => st.logout)
  const [editing, setEditing] = useState(false)
  const [emailEditing, setEmailEditing] = useState(false)
  const [newEmail, setNewEmail] = useState('')
  const [emailPassword, setEmailPassword] = useState('')
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [mailBusy, setMailBusy] = useState(false)
  const queryClient = useQueryClient()
  const [exportBusy, setExportBusy] = useState(false)
  const [studyVaultBusy, setStudyVaultBusy] = useState(false)
  const [studyVaultJobId, setStudyVaultJobId] = useState<number | null>(null)
  const [knowledgeWikiBusy, setKnowledgeWikiBusy] = useState(false)
  const [knowledgeWikiJobId, setKnowledgeWikiJobId] = useState<number | null>(null)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [deletePassword, setDeletePassword] = useState('')
  const [deleteConfirmation, setDeleteConfirmation] = useState('')
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState('')
  const [logoutAllOpen, setLogoutAllOpen] = useState(false)

  const exports = useQuery({
    queryKey: ['account', 'exports', user?.id],
    queryFn: accountApi.listExports,
    enabled: !!user?.id,
    refetchInterval: query => query.state.data?.some(
      item => item.status === 'pending' || item.status === 'running'
    ) ? 5000 : false,
  })
  const latestExport = exports.data?.[0]
  const studyVaultExport = useMemo(
    () => exports.data?.find(item => item.id === studyVaultJobId),
    [exports.data, studyVaultJobId],
  )
  const studyVaultActive = studyVaultBusy
    || studyVaultExport?.status === 'pending'
    || studyVaultExport?.status === 'running'
  const knowledgeWikiExport = useMemo(
    () => exports.data?.find(item => item.id === knowledgeWikiJobId),
    [exports.data, knowledgeWikiJobId],
  )
  const knowledgeWikiActive = knowledgeWikiBusy
    || knowledgeWikiExport?.status === 'pending'
    || knowledgeWikiExport?.status === 'running'

  const closeDelete = () => {
    setDeleteOpen(false)
    setDeletePassword('')
    setDeleteConfirmation('')
    setDeleteError('')
  }

  const deleteAccount = async () => {
    if (!user || deleteConfirmation !== user.username || !deletePassword) return
    setDeleteBusy(true)
    setDeleteError('')
    try {
      await accountApi.deleteAccount(deletePassword, deleteConfirmation)
      // The server has disabled this account, but cleanup is still pending.
      logout({ allDevices: true, clearSavedPassword: true })
      try {
        await purgeDeletedAccountLocalData(user)
      } catch {
        // Local cleanup can fail if another tab keeps IndexedDB open.
        // Never treat this as a completed deletion.
        sessionStorage.setItem('maieutor.local-delete-warning', '1')
      }
      closeDelete()
      navigate('/login?deleted=pending', { replace: true })
    } catch (error) {
      setDeleteError(getApiErrorMessage(error, '暂时无法提交注销请求'))
    } finally {
      setDeleteBusy(false)
    }
  }

  const beginExport = async () => {
    setExportBusy(true)
    try {
      await accountApi.startExport()
      toast.success(tr('正在打包…完成后会通知你。'))
      await queryClient.invalidateQueries({ queryKey: ['account', 'exports', user?.id] })
    } catch (error) {
      toast.error(getApiErrorMessage(error, '无法开始数据导出'))
    } finally { setExportBusy(false) }
  }

  const beginStudyVaultExport = async () => {
    setStudyVaultBusy(true)
    try {
      const job = await accountApi.startStudyVaultExport()
      setStudyVaultJobId(job.id)
      toast.success(tr('正在打包学习数据包…完成后会通知你。'))
      await queryClient.invalidateQueries({ queryKey: ['account', 'exports', user?.id] })
    } catch (error) {
      toast.error(getApiErrorMessage(error, '无法开始学习数据包导出'))
    } finally { setStudyVaultBusy(false) }
  }

  const downloadExport = async (id: number) => {
    try { await accountApi.downloadExport(id) }
    catch (error) { toast.error(getApiErrorMessage(error, '下载失败')) }
  }

  const downloadStudyVault = async (id: number) => {
    try { await accountApi.downloadExport(id, 'maieutor-study-vault') }
    catch (error) { toast.error(getApiErrorMessage(error, '下载失败')) }
  }

  const beginKnowledgeWikiExport = async () => {
    setKnowledgeWikiBusy(true)
    try {
      const job = await accountApi.startKnowledgeWikiExport()
      setKnowledgeWikiJobId(job.id)
      toast.success(tr('正在打包知识 Wiki…完成后会通知你。'))
      await queryClient.invalidateQueries({ queryKey: ['account', 'exports', user?.id] })
    } catch (error) {
      toast.error(getApiErrorMessage(error, '无法开始知识 Wiki 导出'))
    } finally { setKnowledgeWikiBusy(false) }
  }

  const downloadKnowledgeWiki = async (id: number) => {
    try { await accountApi.downloadExport(id, 'maieutor-knowledge-wiki') }
    catch (error) { toast.error(getApiErrorMessage(error, '下载失败')) }
  }


  const reloadAccount = async () => {
    const fresh = await getMe()
    if (fresh) useAuthStore.setState({ user: fresh })
  }

  const resendVerification = async () => {
    setMailBusy(true)
    try {
      await sendVerificationEmail()
      toast.success(tr('验证邮件已发送，请检查邮箱。'))
      await reloadAccount()
    } catch (e) {
      toast.error(getApiErrorMessage(e, '无法发送验证邮件'))
    } finally { setMailBusy(false) }
  }

  const stopPendingEmail = async () => {
    setMailBusy(true)
    try {
      await cancelPendingEmail()
      await reloadAccount()
      toast.success(tr('已取消邮箱修改'))
    } catch (e) {
      toast.error(getApiErrorMessage(e, '无法取消邮箱修改'))
    } finally { setMailBusy(false) }
  }


  const close = () => {
    setEditing(false)
    setCurrent('')
    setNext('')
    setConfirm('')
    setError('')
  }

  const saveEmail = async () => {
    setError('')
    setSaving(true)
    try {
      const result = await changeEmail(emailPassword, newEmail)
      useAuthStore.setState({ user: result.user })
      if (result.status === 'changed') {
        toast.success(tr('邮箱已修改'))
      } else {
        toast.success(trf('验证邮件已发到 {0}。点击邮件里的链接后，新邮箱才会生效。', [newEmail.trim()]))
      }
      setEmailEditing(false)
      setNewEmail('')
      setEmailPassword('')
    } catch (e) {
      setError(getApiErrorMessage(e, '修改邮箱失败'))
    } finally { setSaving(false) }
  }

  const savePassword = async () => {
    setError('')
    if (next.length < 12) { setError(tr('密码至少 12 位')); return }
    if (next !== confirm) { setError(tr('两次输入的密码不一致')); return }
    setSaving(true)
    try {
      await changePassword(current, next)
      await clearSavedLogin()
      toast.success(tr('密码已修改'))
      close()
    } catch (e) {
      setError(getApiErrorMessage(e, '修改密码失败'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <Group title={tr('基本信息')}>
        <Rows>
          <Row label={tr('用户名')} hint={tr('用户名用于登录，暂不支持修改。')}>
            <span>{user?.username} {user?.is_admin && <Badge>{tr('管理员')}</Badge>}</span>
          </Row>
          <Row label={tr('邮箱')}>
            <span>{user?.email} {emailEnabled &&
              <Badge>{tr(user?.email_verified ? '已验证' : '未验证')}</Badge>}</span>
            <Button size="sm" onClick={() => { setError(''); setEmailEditing(true) }}>{tr('修改')}</Button>
          </Row>
          {emailEnabled && !user?.email_verified && !user?.pending_email && (
            <Row label={tr('验证邮箱')} hint={tr('邮箱还没有验证。验证后可以用邮件找回密码。')}>
              <Button size="sm" loading={mailBusy} onClick={() => void resendVerification()}>{tr('发送验证邮件')}</Button>
            </Row>
          )}
          {emailEnabled && user?.pending_email && (
            <Row label={trf('待验证：{0}', [user.pending_email])}
              hint={tr('点击新邮箱收到的链接，确认后才会更新。')}>
              <Button size="sm" loading={mailBusy} onClick={() => void resendVerification()}>{tr('重新发送')}</Button>
              <Button size="sm" variant="ghost" disabled={mailBusy} onClick={() => void stopPendingEmail()}>{tr('取消')}</Button>
            </Row>
          )}
          <Row label={tr('注册时间')}>{user?.created_at ? formatStamp(user.created_at) : '—'}</Row>
          <Row label={tr('最近登录')}>{user?.last_login_at ? formatStamp(user.last_login_at) : tr('从未登录')}</Row>
        </Rows>
      </Group>
      <Group title={tr('密码')}>
        <Rows>
          <Row label={tr('修改密码')} hint={tr('修改后其他设备需要重新登录，当前设备保持登录。')}>
            <Button size="sm" onClick={() => setEditing(true)}>{tr('修改密码')}</Button>
          </Row>
        </Rows>
      </Group>
      <Group title={tr('你的数据')}>
        <Rows>
          <Row label={tr('导出全部数据')}
            hint={tr('打包你的学习记录、对话、笔记、资料文件等，生成后 24 小时内可以下载。不包含密码和 API Key。')}>
            {latestExport?.status === 'ready' && latestExport.expires_at ? (
              <Button size="sm" variant="primary" onClick={() => void downloadExport(latestExport.id)}>
                {trf('下载（{0}）', [latestExport.size_bytes
                  ? (latestExport.size_bytes / 1024 / 1024).toFixed(1) + ' MB' : 'ZIP'])}
              </Button>
            ) : (
              <Button size="sm" loading={exportBusy || latestExport?.status === 'pending' || latestExport?.status === 'running'}
                disabled={latestExport?.status === 'pending' || latestExport?.status === 'running'}
                onClick={() => void beginExport()}>
                {tr(latestExport?.status === 'pending' || latestExport?.status === 'running'
                  ? '正在打包…完成后会通知你。'
                  : latestExport?.status === 'failed' ? '重试' : '开始导出')}
              </Button>
            )}
          </Row>
          {latestExport?.status === 'ready' && latestExport.expires_at && (
            <Row label={tr('有效期')}>
              <span>{trf('{0} 前有效', [formatStamp(latestExport.expires_at)])}</span>
            </Row>
          )}
          <Row label={tr('导出学习数据包')}
            hint={tr('只打包学习记录、笔记、复习卡片与学习计划等学习数据，方便迁移或备份。')}>
            {studyVaultExport?.status === 'ready' && studyVaultExport.expires_at ? (
              <Button size="sm" variant="primary" onClick={() => void downloadStudyVault(studyVaultExport.id)}>
                {trf('下载学习数据包（{0}）', [studyVaultExport.size_bytes
                  ? (studyVaultExport.size_bytes / 1024 / 1024).toFixed(1) + ' MB' : 'ZIP'])}
              </Button>
            ) : (
              <Button size="sm" loading={studyVaultActive}
                disabled={studyVaultExport?.status === 'pending' || studyVaultExport?.status === 'running'}
                onClick={() => void beginStudyVaultExport()}>
                {tr(studyVaultActive
                  ? '正在打包学习数据包…'
                  : studyVaultExport?.status === 'failed' ? '重试' : '导出学习数据包')}
              </Button>
            )}
          </Row>
          {studyVaultExport?.status === 'failed' && (
            <Row label={tr('学习数据包状态')}>
              <span>{tr('上次学习数据包导出失败')}</span>
            </Row>
          )}
          <Row label={tr('导出知识 Wiki')}
            hint={tr('导出 Obsidian / Markdown Wiki 可直接导入的 ZIP：资料、章节、笔记、错题总索引与双链。')}>
            {knowledgeWikiExport?.status === 'ready' && knowledgeWikiExport.expires_at ? (
              <Button size="sm" variant="primary" onClick={() => void downloadKnowledgeWiki(knowledgeWikiExport.id)}>
                {trf('下载知识 Wiki（{0}）', [knowledgeWikiExport.size_bytes
                  ? (knowledgeWikiExport.size_bytes / 1024 / 1024).toFixed(1) + ' MB' : 'ZIP'])}
              </Button>
            ) : (
              <Button size="sm" loading={knowledgeWikiActive}
                disabled={knowledgeWikiExport?.status === 'pending' || knowledgeWikiExport?.status === 'running'}
                onClick={() => void beginKnowledgeWikiExport()}>
                {tr(knowledgeWikiActive
                  ? '正在打包知识 Wiki…'
                  : knowledgeWikiExport?.status === 'failed' ? '重试' : '导出知识 Wiki')}
              </Button>
            )}
          </Row>
          {knowledgeWikiExport?.status === 'failed' && (
            <Row label={tr('知识 Wiki 状态')}>
              <span>{tr('上次知识 Wiki 导出失败')}</span>
            </Row>
          )}
          {latestExport?.status === 'failed' && (
            <Row label={tr('导出状态')}>
              <span>{tr('上次导出失败')}</span>
            </Row>
          )}
          {exports.isError && <Notice tone="danger">{tr('暂时无法读取导出任务')}</Notice>}
        </Rows>
      </Group>

      <Group title={tr('危险操作')}>
        <Rows>
          <Row label={tr('注销账号')}
            hint={tr('永久删除账号和全部学习数据，无法恢复。建议先导出数据。')}>
            <Button size="sm" variant="danger" onClick={() => setDeleteOpen(true)}>
              {tr('注销账号')}
            </Button>
          </Row>
        </Rows>
        <p style={{ fontSize: 12, color: 'var(--mx-text-3)', marginTop: 12 }}>
          {tr('确认注销立即停用账号。在线数据分阶段清理；历史灾难恢复备份按实际日龄最多保留 14 天。')}
        </p>
      </Group>

      <Group title={tr('登录设备')}>
        <Rows>
          <Row label={tr('退出所有设备')} hint={tr('所有设备的登录状态都会失效，包括当前设备。')}>
            <Button size="sm" variant="danger" onClick={() => setLogoutAllOpen(true)}>{tr('退出所有设备')}</Button>
          </Row>
        </Rows>
      </Group>
      <Confirm
        open={logoutAllOpen}
        onOpenChange={setLogoutAllOpen}
        tone="danger"
        title={tr('退出所有设备')}
        description={tr('确定退出所有设备？所有设备的登录状态都会失效。')}
        confirmLabel={tr('退出所有设备')}
        cancelLabel={tr('取消')}
        onConfirm={() => {
          logout({ allDevices: true })
        }}
      />
      <Dialog open={deleteOpen} onOpenChange={v => !v && closeDelete()}
        title={tr('注销账号')}
        description={tr('将永久删除：账号、学习记录、对话、笔记、资料文件、记忆，以及已连接应用的授权。此操作无法撤销。')}
        footer={<>
          <Button onClick={closeDelete}>{tr('取消')}</Button>
          <Button variant="danger" loading={deleteBusy}
            disabled={!deletePassword || deleteConfirmation !== user?.username}
            onClick={() => void deleteAccount()}>{tr('永久删除')}</Button>
        </>}>
        <div style={{ display: 'grid', gap: 12 }}>
          <Notice tone="warning">{tr('请求被接受后立即停用账号，但只有全部在线数据完成清理后才算注销完成。历史灾难恢复备份按真实日龄最多保留 14 天。')}</Notice>
          <Field label={tr('当前密码')} htmlFor="account-delete-password">
            <Input id="account-delete-password" type="password" autoComplete="current-password"
              value={deletePassword} onChange={e => setDeletePassword(e.target.value)} />
          </Field>
          <Field label={trf('输入你的用户名 {0} 以确认', [user?.username || ''])}
            htmlFor="account-delete-confirm">
            <Input id="account-delete-confirm" autoComplete="off" value={deleteConfirmation}
              onChange={e => setDeleteConfirmation(e.target.value)} />
          </Field>
          {deleteError && <Notice tone="danger" role="alert">{deleteError}</Notice>}
        </div>
      </Dialog>
      <Dialog open={emailEditing} onOpenChange={v => !v && setEmailEditing(false)} title={tr('修改邮箱')}
        description={tr(emailEnabled ? '新邮箱验证完成后才会生效。' : '未配置邮件服务时，新邮箱会直接生效。')}
        footer={<>
          <Button onClick={() => setEmailEditing(false)}>{tr('取消')}</Button>
          <Button variant="primary" loading={saving} onClick={() => void saveEmail()}>{tr('保存')}</Button>
        </>}>
        <div style={{ display: 'grid', gap: 12 }}>
          <Field label={tr('新邮箱')} htmlFor="account-new-email">
            <Input id="account-new-email" type="email" autoComplete="email" value={newEmail} onChange={e => setNewEmail(e.target.value)} />
          </Field>
          <Field label={tr('当前密码')} htmlFor="account-email-password">
            <Input id="account-email-password" type="password" autoComplete="current-password" value={emailPassword} onChange={e => setEmailPassword(e.target.value)} />
          </Field>
          {error && <Notice role="alert" tone="danger">{error}</Notice>}
        </div>
      </Dialog>
      <Dialog open={editing} onOpenChange={v => !v && close()} title={tr('修改密码')}
        description={tr('保存后其他设备需要重新登录。')} footer={
          <>
            <Button onClick={close}>{tr('取消')}</Button>
            <Button variant="primary" loading={saving} onClick={() => void savePassword()}>{tr('保存')}</Button>
          </>
        }>
        <div style={{ display: 'grid', gap: 12 }}>
          <Field label={tr('当前密码')} htmlFor="account-current">
            <Input id="account-current" type="password" autoComplete="current-password" value={current} onChange={e => setCurrent(e.target.value)} />
          </Field>
          <Field label={tr('新密码')} htmlFor="account-next" hint={tr('至少 12 位，不要包含用户名。')}>
            <Input id="account-next" type="password" autoComplete="new-password" value={next} onChange={e => setNext(e.target.value)} />
          </Field>
          <Field label={tr('确认新密码')} htmlFor="account-confirm">
            <Input id="account-confirm" type="password" autoComplete="new-password" value={confirm} onChange={e => setConfirm(e.target.value)} />
          </Field>
          {error && <Notice role="alert" tone="danger">{error}</Notice>}
        </div>
      </Dialog>
    </>
  )
}
