import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, Plug, Plus, RefreshCw, Trash2 } from 'lucide-react'
import {
  Badge,
  Button,
  Confirm,
  Empty,
  Field,
  Input,
  Notice,
  Select,
  Skeleton,
  Switch,
  toast,
} from '../../../ui'
import { tr, trf, useLocaleStore, type Locale } from '../../../i18n'
import { captureApiSession } from '../../../services/sessionScope'
import { ApiRequestError, getApiErrorMessage } from '../../../services/apiClient'
import {
  createExternalMcpServer,
  deleteExternalMcpServer,
  listExternalMcpServers,
  syncExternalMcpServer,
  updateExternalMcpServer,
  type ExternalMcpServerItem,
  type ExternalMcpToolPolicy,
  type ExternalMcpTransport,
} from '../../../services/externalMcpApi'
import { formatStamp } from '../../../lib/dates'
import { Group } from '../SettingsDialog'
import c from './connections.module.css'

const QUERY_KEY = ['external-mcp', 'servers'] as const

type ServerStatusKind = 'connected' | 'failed' | 'pending'

function serverStatusKind(server: ExternalMcpServerItem): ServerStatusKind {
  const status = (server.last_status ?? '').trim().toLowerCase()
  if (status === 'untested' || status === 'pending') {
    return 'pending'
  }
  if (
    status === 'error'
    || status === 'failed'
    || status === 'unreachable'
    || (Boolean(server.last_error) && !['ok', 'connected', 'synced', 'ready'].includes(status))
  ) {
    return 'failed'
  }
  if (['ok', 'connected', 'synced', 'ready'].includes(status) || Boolean(server.last_synced_at)) {
    return 'connected'
  }
  return 'pending'
}

function isNotFoundError(error: unknown): boolean {
  return error instanceof ApiRequestError && error.status === 404
}

function isValidHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw.trim())
    return (parsed.protocol === 'https:' || parsed.protocol === 'http:') && Boolean(parsed.hostname)
  } catch {
    return false
  }
}

function statusBadgeLabel(server: ExternalMcpServerItem, kind: ServerStatusKind, locale: Locale): string {
  const count = server.tool_count || server.tools.length
  if (kind === 'connected') {
    return locale === 'en-US'
      ? `Connected · ${count} ${count === 1 ? 'tool' : 'tools'}`
      : trf('已连接 · {0} 个工具', [count])
  }
  if (kind === 'failed') {
    return locale === 'en-US' ? 'Connection failed' : tr('连接失败')
  }
  return locale === 'en-US' ? 'Not tested' : tr('待测试')
}

export function ExternalMcpServersSection({
  silentOnUnavailable = false,
}: {
  silentOnUnavailable?: boolean
}) {
  const locale: Locale = useLocaleStore(state => state.locale)
  const qc = useQueryClient()
  const scope = captureApiSession()
  const query = useQuery({
    queryKey: [...QUERY_KEY, scope.userId],
    queryFn: () => listExternalMcpServers(scope),
    retry: false,
  })

  const [formOpen, setFormOpen] = useState(false)
  const [name, setName] = useState('')
  const [url, setUrl] = useState('')
  const [transport, setTransport] = useState<ExternalMcpTransport>('streamable_http')
  const [toolPolicy, setToolPolicy] = useState<ExternalMcpToolPolicy>('read_only')
  const [authToken, setAuthToken] = useState('')
  const [authHeaderName, setAuthHeaderName] = useState('Authorization')
  const [formError, setFormError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)

  const [togglingId, setTogglingId] = useState<number | null>(null)
  const [syncingId, setSyncingId] = useState<number | null>(null)
  const [expandedIds, setExpandedIds] = useState<Record<number, boolean>>({})
  const [deleteTarget, setDeleteTarget] = useState<ExternalMcpServerItem | null>(null)

  const groupTitle = locale === 'en-US'
    ? 'External tools for Coach (MCP)'
    : tr('主教练连接的外部工具 (MCP)')
  const groupDesc = locale === 'en-US'
    ? 'Let the Coach use your external MCP tools during study chats. External tools are automatically disabled during independent checks.'
    : tr('让主教练在日常学习对话中按需调用你的外部 MCP 工具（如笔记库、文档或代码仓库）。独立复测期间会自动禁用外部工具。')

  const resetForm = () => {
    setFormOpen(false)
    setName('')
    setUrl('')
    setTransport('streamable_http')
    setToolPolicy('read_only')
    setAuthToken('')
    setAuthHeaderName('Authorization')
    setFormError(null)
  }

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault()
    const cleanName = name.trim()
    const cleanUrl = url.trim()
    if (!cleanName) {
      setFormError(locale === 'en-US' ? 'Please enter a server name.' : tr('请填写外部工具名称'))
      return
    }
    if (!isValidHttpUrl(cleanUrl)) {
      setFormError(
        locale === 'en-US'
          ? 'Please enter a valid http:// or https:// MCP server URL.'
          : tr('请填写有效的 http:// 或 https:// 服务地址'),
      )
      return
    }
    setFormError(null)
    setCreating(true)
    try {
      const cleanToken = authToken.trim()
      const cleanHeader = authHeaderName.trim() || 'Authorization'
      const created = await createExternalMcpServer(
        {
          name: cleanName,
          url: cleanUrl,
          transport,
          tool_policy: toolPolicy,
          ...(cleanToken ? { auth_token: cleanToken, auth_header_name: cleanHeader } : {}),
        },
        scope,
      )
      scope.assertActive()
      resetForm()
      await qc.invalidateQueries({ queryKey: QUERY_KEY })
      const createdKind = serverStatusKind(created)
      const count = created.tool_count || created.tools.length
      if (createdKind === 'failed') {
        toast.warning(
          created.last_error
            ? (locale === 'en-US'
              ? `Saved ${created.name}, but connection check failed: ${created.last_error}`
              : trf('已保存 {0}，但连接测试失败：{1}', [created.name, created.last_error]))
            : (locale === 'en-US'
              ? `Saved ${created.name}, but connection check failed. Try "Sync tools".`
              : trf('已保存 {0}，但首次连接测试失败，可稍后点击「同步工具」重试', [created.name])),
        )
      } else {
        toast.success(
          count > 0
            ? (locale === 'en-US'
              ? `Added ${created.name} (${count} tools found)`
              : trf('已添加 {0}，发现 {1} 个工具', [created.name, count]))
            : (locale === 'en-US'
              ? `Added ${created.name}. Click "Sync tools" to test the connection.`
              : trf('已添加 {0}，可点击「同步工具」测试连接', [created.name])),
        )
      }
    } catch (error) {
      const message = getApiErrorMessage(
        error,
        locale === 'en-US' ? 'Could not add external MCP server' : tr('添加外部 MCP 失败'),
      )
      setFormError(message)
      toast.error(message)
    } finally {
      setCreating(false)
    }
  }

  const handleToggle = async (server: ExternalMcpServerItem, enabled: boolean) => {
    setTogglingId(server.id)
    try {
      await updateExternalMcpServer(server.id, { enabled }, scope)
      scope.assertActive()
      await qc.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(
        enabled
          ? (locale === 'en-US' ? `Enabled ${server.name}` : trf('已启用 {0}', [server.name]))
          : (locale === 'en-US' ? `Paused ${server.name}` : trf('已暂停 {0}', [server.name])),
      )
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          locale === 'en-US' ? 'Could not update server state' : tr('更新状态失败'),
        ),
      )
    } finally {
      setTogglingId(null)
    }
  }

  const handleSync = async (server: ExternalMcpServerItem) => {
    setSyncingId(server.id)
    try {
      const updated = await syncExternalMcpServer(server.id, scope)
      scope.assertActive()
      await qc.invalidateQueries({ queryKey: QUERY_KEY })
      const kind = serverStatusKind(updated)
      if (kind === 'failed') {
        toast.error(
          updated.last_error
            || (locale === 'en-US' ? 'Connection test failed' : tr('同步工具失败，请检查地址或认证')),
        )
      } else {
        const count = updated.tool_count || updated.tools.length
        toast.success(
          locale === 'en-US'
            ? `Synced ${updated.name}: ${count} ${count === 1 ? 'tool' : 'tools'} available`
            : trf('已同步 {0}，发现 {1} 个可用工具', [updated.name, count]),
        )
      }
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          locale === 'en-US' ? 'Could not sync tools' : tr('同步工具失败'),
        ),
      )
    } finally {
      setSyncingId(null)
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget) return
    const target = deleteTarget
    try {
      await deleteExternalMcpServer(target.id, scope)
      scope.assertActive()
      setDeleteTarget(null)
      await qc.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(locale === 'en-US' ? `Deleted ${target.name}` : trf('已删除 {0}', [target.name]))
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          locale === 'en-US' ? 'Could not delete server' : tr('删除失败'),
        ),
      )
      throw error
    }
  }

  const toggleExpanded = (id: number) => {
    setExpandedIds(prev => ({ ...prev, [id]: !prev[id] }))
  }

  if (query.isPending) {
    if (silentOnUnavailable) return null
    return (
      <Group title={groupTitle}>
        <Skeleton height={50} />
      </Group>
    )
  }

  if (query.isError) {
    if (isNotFoundError(query.error) || silentOnUnavailable) {
      return null
    }
    return (
      <Group title={groupTitle} desc={groupDesc}>
        <Notice
          tone="ink"
          title={locale === 'en-US' ? 'Could not load external MCP tools' : tr('暂时无法读取外部 MCP 工具')}
          actions={
            <Button size="sm" onClick={() => void query.refetch()}>
              {locale === 'en-US' ? 'Retry' : tr('重试')}
            </Button>
          }
        >
          {getApiErrorMessage(
            query.error,
            locale === 'en-US' ? 'Please try again later.' : tr('请稍后再试。'),
          )}
        </Notice>
      </Group>
    )
  }

  const servers = query.data ?? []

  return (
    <Group title={groupTitle} desc={groupDesc}>
      {servers.length === 0 && !formOpen && (
        <Empty
          align="start"
          title={locale === 'en-US' ? 'No external MCP tools yet' : tr('还没有连接外部 MCP 工具')}
          body={
            locale === 'en-US'
              ? 'Add an external MCP server (such as Obsidian, Notion, or docs) so the Coach can query your references when needed.'
              : tr('添加你的外部 MCP 服务（如笔记库、文档或代码工具）后，主教练就能在学习对话中按需查询参考资料。')
          }
          actions={
            <Button size="sm" icon={<Plus />} onClick={() => setFormOpen(true)}>
              {locale === 'en-US' ? 'Add external MCP' : tr('添加外部 MCP')}
            </Button>
          }
        />
      )}

      {servers.length > 0 && (
        <>
          <ul className={c.tokenList}>
            {servers.map(server => {
              const kind = serverStatusKind(server)
              const expanded = Boolean(expandedIds[server.id])
              const badgeTone = kind === 'connected' ? 'success' : kind === 'failed' ? 'danger' : 'neutral'
              return (
                <li key={server.id} className={c.tokenRow} data-mcp-server={server.id}>
                  <div className={c.tokenInfo}>
                    <strong>
                      <Plug size={14} aria-hidden />
                      {server.name}
                      <Badge tone={badgeTone}>{statusBadgeLabel(server, kind, locale)}</Badge>
                      <Badge variant="outline">
                        {server.tool_policy === 'allow_all'
                          ? (locale === 'en-US' ? 'Read & write' : tr('允许读写'))
                          : (locale === 'en-US' ? 'Read-only' : tr('仅只读'))}
                      </Badge>
                    </strong>
                    <span>
                      <code>{server.url}</code>
                      {' · '}
                      {server.transport === 'sse' ? 'SSE' : 'Streamable HTTP'}
                      {server.has_auth_token
                        ? ` · ${locale === 'en-US' ? 'Auth' : tr('已配置认证')} (${server.auth_header_name || 'Authorization'})`
                        : ''}
                      {server.last_synced_at
                        ? ` · ${locale === 'en-US' ? 'Synced' : tr('最近同步')} ${formatStamp(server.last_synced_at)}`
                        : ''}
                    </span>
                    {kind === 'failed' && server.last_error && (
                      <span role="status">{server.last_error}</span>
                    )}
                    {server.tools.length > 0 && (
                      <div className={c.scopes}>
                        <Button
                          size="sm"
                          variant="ghost"
                          icon={expanded ? <ChevronDown /> : <ChevronRight />}
                          aria-expanded={expanded}
                          onClick={() => toggleExpanded(server.id)}
                        >
                          {expanded
                            ? (locale === 'en-US' ? 'Hide tools' : tr('收起工具'))
                            : (locale === 'en-US'
                              ? `View tools (${server.tools.length})`
                              : trf('查看工具 ({0})', [server.tools.length]))}
                        </Button>
                      </div>
                    )}
                    {expanded && server.tools.length > 0 && (
                      <div className={c.scopes} data-mcp-tools={server.id}>
                        {server.tools.map(tool => (
                          <Badge
                            key={tool.name}
                            variant="outline"
                            tone={tool.read_only ? 'neutral' : 'warning'}
                            title={tool.description || tool.name}
                          >
                            <code>{tool.name}</code>
                          </Badge>
                        ))}
                      </div>
                    )}
                  </div>
                  <div className={c.tokenActions}>
                    <Switch
                      checked={server.enabled}
                      disabled={togglingId === server.id}
                      ariaLabel={
                        locale === 'en-US'
                          ? `Enable ${server.name}`
                          : trf('启用 {0}', [server.name])
                      }
                      onCheckedChange={next => void handleToggle(server, next)}
                    />
                    <Button
                      size="sm"
                      icon={<RefreshCw />}
                      loading={syncingId === server.id}
                      onClick={() => void handleSync(server)}
                    >
                      {locale === 'en-US' ? 'Sync tools' : tr('同步工具')}
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      icon={<Trash2 />}
                      onClick={() => setDeleteTarget(server)}
                    >
                      {locale === 'en-US' ? 'Delete' : tr('删除')}
                    </Button>
                  </div>
                </li>
              )
            })}
          </ul>
          {!formOpen && (
            <div className={c.tokenActions}>
              <Button size="sm" icon={<Plus />} onClick={() => setFormOpen(true)}>
                {locale === 'en-US' ? 'Add external MCP' : tr('添加外部 MCP')}
              </Button>
            </div>
          )}
        </>
      )}

      {formOpen && (
        <form className={c.tokenForm} onSubmit={e => void handleCreate(e)}>
          <Field
            label={locale === 'en-US' ? 'Name' : tr('工具名称')}
            htmlFor="mx-ext-mcp-name"
          >
            <Input
              id="mx-ext-mcp-name"
              value={name}
              maxLength={80}
              placeholder={locale === 'en-US' ? 'e.g. Obsidian Vault' : tr('例如：Obsidian 笔记库')}
              onChange={e => setName(e.target.value)}
            />
          </Field>
          <Field
            label={locale === 'en-US' ? 'Server URL' : tr('服务地址')}
            htmlFor="mx-ext-mcp-url"
          >
            <Input
              id="mx-ext-mcp-url"
              type="url"
              value={url}
              maxLength={500}
              placeholder="https://example.com/mcp"
              onChange={e => setUrl(e.target.value)}
            />
          </Field>
          <Field
            label={locale === 'en-US' ? 'Transport' : tr('传输协议')}
            htmlFor="mx-ext-mcp-transport"
          >
            <Select
              id="mx-ext-mcp-transport"
              ariaLabel={locale === 'en-US' ? 'Transport' : tr('传输协议')}
              value={transport}
              onValueChange={value => setTransport(value as ExternalMcpTransport)}
              options={[
                { value: 'streamable_http', label: 'Streamable HTTP' },
                { value: 'sse', label: 'SSE' },
              ]}
            />
          </Field>
          <Field
            label={locale === 'en-US' ? 'Tool permission' : tr('工具权限')}
            htmlFor="mx-ext-mcp-policy"
          >
            <Select
              id="mx-ext-mcp-policy"
              ariaLabel={locale === 'en-US' ? 'Tool permission' : tr('工具权限')}
              value={toolPolicy}
              onValueChange={value => setToolPolicy(value as ExternalMcpToolPolicy)}
              options={[
                {
                  value: 'read_only',
                  label: locale === 'en-US' ? 'Read-only tools (recommended)' : tr('仅只读工具（推荐）'),
                },
                {
                  value: 'allow_all',
                  label: locale === 'en-US' ? 'Allow read & write tools' : tr('允许读写工具'),
                },
              ]}
            />
          </Field>
          <Field
            label={locale === 'en-US' ? 'Auth token' : tr('认证令牌')}
            optional
            htmlFor="mx-ext-mcp-token"
          >
            <Input
              id="mx-ext-mcp-token"
              type="password"
              autoComplete="off"
              value={authToken}
              placeholder={locale === 'en-US' ? 'Leave blank if not required' : tr('留空表示无需认证')}
              onChange={e => setAuthToken(e.target.value)}
            />
          </Field>
          <Field
            label={locale === 'en-US' ? 'Auth header' : tr('认证请求头')}
            optional
            hint={
              locale === 'en-US'
                ? 'Defaults to Authorization (Bearer token). Change to e.g. X-API-Key if required.'
                : tr('默认使用 Authorization，如服务端需要可改为 X-API-Key 等。')
            }
            htmlFor="mx-ext-mcp-header"
          >
            <Input
              id="mx-ext-mcp-header"
              value={authHeaderName}
              maxLength={64}
              placeholder="Authorization"
              onChange={e => setAuthHeaderName(e.target.value)}
            />
          </Field>
          {formError && <Notice tone="warning">{formError}</Notice>}
          <div className={c.tokenActions}>
            <Button type="submit" variant="primary" size="sm" loading={creating}>
              {locale === 'en-US' ? 'Add server' : tr('保存并添加')}
            </Button>
            <Button size="sm" variant="ghost" disabled={creating} onClick={resetForm}>
              {locale === 'en-US' ? 'Cancel' : tr('取消')}
            </Button>
          </div>
        </form>
      )}

      <Confirm
        open={deleteTarget !== null}
        onOpenChange={open => { if (!open) setDeleteTarget(null) }}
        tone="danger"
        title={
          deleteTarget
            ? (locale === 'en-US'
              ? `Delete ${deleteTarget.name}?`
              : trf('删除外部工具「{0}」？', [deleteTarget.name]))
            : ''
        }
        description={
          locale === 'en-US'
            ? 'The Coach will stop calling tools from this MCP server and its stored credentials will be removed.'
            : tr('删除后，主教练将立即停止调用该服务的工具，已保存的认证信息也会一并清除。')
        }
        confirmLabel={locale === 'en-US' ? 'Delete' : tr('删除')}
        onConfirm={handleDelete}
      />
    </Group>
  )
}
