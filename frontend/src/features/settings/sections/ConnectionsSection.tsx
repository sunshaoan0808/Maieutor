import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, Unplug } from 'lucide-react'
import { Badge, Button, Confirm, Empty, Notice, RadioCards, Segmented, Skeleton, toast } from '../../../ui'
import { ApiRequestError, getApiErrorMessage } from '../../../services/apiClient'
import {
  disconnectApp,
  listConnectedApps,
  setConnectionLifetime,
  type ConnectedApp,
} from '../../../services/oauthApi'
import {
  getExternalChatSettings,
  setExternalChatMemorySource,
  type ExternalChatMemorySource,
} from '../../../services/externalChatApi'
import { captureApiSession, type ApiSessionScope } from '../../../services/sessionScope'
import { useAuthStore } from '../../../stores/authStore'
import { formatStamp, shortDate } from '../../../lib/dates'
import { lifetimeLabel, scopeShort } from '../../oauth/oauthText'
import { Group, Row, Rows } from '../SettingsDialog'
import c from './connections.module.css'
import { PersonalTokensSection } from './PersonalTokensSection'

const QUERY_KEY = ['oauth', 'grants'] as const

function McpAddress() {
  const address = `${window.location.origin}/api/mcp`
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(address)
      toast.success('已复制')
    } catch {
      toast.error('复制失败，请手动选择地址')
    }
  }
  return (
    <Rows>
      <Row label="连接地址" hint="在 ChatGPT 的开发者模式里新建连接，填这个地址，认证方式选 OAuth。">
        <div className={c.controls}>
          <code className={c.address}>{address}</code>
          <Button size="sm" icon={<Copy />} onClick={() => void copy()}>
            复制
          </Button>
        </div>
      </Row>
    </Rows>
  )
}

function Connection({ app, options }: { app: ConnectedApp; options: number[] }) {
  const client = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const lifetime = useMutation({
    mutationFn: (days: number) => setConnectionLifetime(app.id, days),
    onSuccess: () => {
      toast.success('已保存')
      void client.invalidateQueries({ queryKey: QUERY_KEY })
    },
    onError: error => toast.error(getApiErrorMessage(error, '保存失败')),
  })

  const disconnect = async () => {
    try {
      await disconnectApp(app.id)
      toast.success(`已断开 ${app.client.name}`)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '断开失败'))
    } finally {
      setConfirming(false)
      void client.invalidateQueries({ queryKey: QUERY_KEY })
    }
  }

  return (
    <Row
      label={
        <span className={c.name}>
          {app.client.name}
          {app.client.host && <Badge variant="outline">{app.client.host}</Badge>}
        </span>
      }
      hint={
        <span className={c.meta}>
          <span>{`连接于 ${shortDate(app.created_at)} · 最近使用 ${formatStamp(app.last_used_at)}`}</span>
          {app.expires_at && <span>{`${shortDate(app.expires_at)} 前不用就会自动断开`}</span>}
          <span className={c.scopes}>
            {app.scopes.map(scope => (
              <Badge key={scope.scope}>{scopeShort(scope)}</Badge>
            ))}
          </span>
        </span>
      }
    >
      <div className={c.controls}>
        <Segmented
          size="sm"
          ariaLabel="多久不用就断开"
          value={String(app.lifetime_days)}
          onChange={value => lifetime.mutate(Number(value))}
          options={options.map(days => ({ value: String(days), label: lifetimeLabel(days) }))}
        />
        <Button size="sm" variant="danger" icon={<Unplug />} onClick={() => setConfirming(true)}>
          断开
        </Button>
      </div>
      <Confirm
        open={confirming}
        onOpenChange={setConfirming}
        tone="danger"
        title={`断开 ${app.client.name}？`}
        description="断开后，它立即无法再读取或同步你在启问里的数据。需要时可以在它那里重新连接。"
        confirmLabel="断开"
        onConfirm={disconnect}
      />
    </Row>
  )
}

const memorySourceLabel = (source: ExternalChatMemorySource) =>
  source === 'internal' ? '由启问提炼' : '由 ChatGPT 提供'

/** Keep selection at the last confirmed server value, including while saving. */
function MemorySourceSettings({ userId }: { userId: number }) {
  const client = useQueryClient()
  const session = captureApiSession()
  const queryKey = ['external-chat', 'settings', userId] as const
  const settings = useQuery({
    queryKey,
    queryFn: ({ signal }) => getExternalChatSettings(signal, session),
    retry: false,
  })
  const save = useMutation({
    mutationFn: ({ source, session: scope }: { source: ExternalChatMemorySource; session: ApiSessionScope }) =>
      setExternalChatMemorySource(source, scope),
    onMutate: () => client.cancelQueries({ queryKey, exact: true }),
    onSuccess: (value, { session: scope }) => {
      if (scope.signal.aborted) return
      client.setQueryData(queryKey, value)
      toast.success('已保存记忆来源')
    },
    onError: (error, { session: scope }) => {
      if (!scope.signal.aborted) toast.error(getApiErrorMessage(error, '保存记忆来源失败'))
    },
  })

  if (settings.isPending) {
    return <Group title="同步聊天的记忆来源"><Skeleton height={56} /></Group>
  }
  if (settings.isError) {
    return (
      <Group title="同步聊天的记忆来源">
        <Notice
          tone="danger"
          title="读取记忆来源失败"
          actions={<Button size="sm" onClick={() => void settings.refetch()}>重试</Button>}
        >
          {getApiErrorMessage(settings.error, '请稍后再试。')}
        </Notice>
      </Group>
    )
  }

  return (
    <Group
      title="同步聊天的记忆来源"
      desc="仅影响此账号后续同步时的记忆处理。聊天原文仍正常同步；切换不会自动重提炼或迁移历史聊天。"
    >
      <RadioCards<ExternalChatMemorySource>
        ariaLabel="同步聊天的记忆来源"
        value={settings.data.memory_source}
        onValueChange={source => {
          if (save.isPending || session.signal.aborted || session.userId !== userId || source === settings.data.memory_source) return
          save.mutate({ source, session })
        }}
        options={[
          {
            value: 'internal',
            title: '由启问提炼',
            description: '默认方式。启问使用你配置的 AI 提炼记忆，可能产生模型费用；未配置可用 AI 时按规则处理。',
            disabled: save.isPending,
          },
          {
            value: 'mcp',
            title: '由 ChatGPT 提供',
            description: 'ChatGPT 需通过 MCP 提交结构化学习摘要（checkpoint）。启问仅校验并保存待确认记忆，不调用自己的模型；未提交摘要时不会自动回退到内部提炼。',
            disabled: save.isPending,
          },
        ]}
      />
      <Rows>
        <Row
          label="当前已保存"
          hint={save.isPending ? '正在保存，请稍候…' : memorySourceLabel(settings.data.memory_source)}
        />
      </Rows>
      {save.isError && (
        <Notice tone="danger" title="保存记忆来源失败">
          {getApiErrorMessage(save.error, '请稍后再试。')} 当前仍显示上次确认的设置，可重新选择后重试。
        </Notice>
      )}
    </Group>
  )
}

/** OAuth connections this account granted to MCP clients such as ChatGPT. */
export function ConnectionsSection() {
  const userId = useAuthStore(state => state.user?.id)
  const grants = useQuery({ queryKey: QUERY_KEY, queryFn: listConnectedApps, retry: false })

  if (grants.isPending) {
    return (
      <Group>
        <Skeleton height={56} />
      </Group>
    )
  }

  if (grants.isError) {
    if (grants.error instanceof ApiRequestError && grants.error.status === 404) {
      return (
        <Group>
          <Notice tone="ink" title="这个启问部署还没开启应用连接">
            需要在服务端开启 MCP，并配置对外访问地址（PUBLIC_BASE_URL），ChatGPT 才能连接。
          </Notice>
        </Group>
      )
    }
    return (
      <Group>
        <Notice
          tone="danger"
          title="读取已连接的应用失败"
          actions={<Button size="sm" onClick={() => void grants.refetch()}>重试</Button>}
        >
          {getApiErrorMessage(grants.error, '请稍后再试。')}
        </Notice>
      </Group>
    )
  }

  const { grants: apps, lifetime_days_options: options } = grants.data
  return (
    <>
      <Group title="已连接">
        {apps.length === 0 ? (
          <Empty
            align="start"
            title="还没有连接任何应用"
            body="在 ChatGPT 里连接启问后，会出现在这里。你可以随时断开，或者调整多久不用就自动断开。"
          />
        ) : (
          <Rows>
            {apps.map(app => (
              <Connection key={app.id} app={app} options={options} />
            ))}
          </Rows>
        )}
      </Group>
      {userId !== undefined && <MemorySourceSettings key={userId} userId={userId} />}
      {userId !== undefined && <PersonalTokensSection key={`tokens:${userId}`} />}
      <Group title="连接一个新应用">
        <McpAddress />
      </Group>
    </>
  )
}
