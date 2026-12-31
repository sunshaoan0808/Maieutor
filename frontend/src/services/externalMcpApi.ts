import { apiFetch } from './apiClient'
import type { ApiSessionScope } from './sessionScope'

export type ExternalMcpTransport = 'streamable_http' | 'sse'
export type ExternalMcpToolPolicy = 'read_only' | 'allow_all'

export interface ExternalMcpToolItem {
  name: string
  description: string
  read_only: boolean
  prefixed_name?: string
  allowed?: boolean
}

export interface ExternalMcpServerItem {
  id: number
  name: string
  slug: string
  transport: ExternalMcpTransport
  url: string
  auth_header_name: string
  has_auth_token: boolean
  enabled: boolean
  tool_policy: ExternalMcpToolPolicy
  tools: ExternalMcpToolItem[]
  tool_count: number
  exposed_tool_count?: number
  last_status: string | null
  last_error: string | null
  last_synced_at: string | null
}

export interface ExternalMcpServerCreatePayload {
  name: string
  slug?: string
  url: string
  transport: ExternalMcpTransport
  auth_header_name?: string
  auth_token?: string
  tool_policy?: ExternalMcpToolPolicy
  enabled?: boolean
  test_on_create?: boolean
}

export interface ExternalMcpServerPatchPayload {
  name?: string
  slug?: string
  url?: string
  transport?: ExternalMcpTransport
  auth_header_name?: string
  auth_token?: string
  clear_auth_token?: boolean
  tool_policy?: ExternalMcpToolPolicy
  enabled?: boolean
}

type ServerListResponse =
  | ExternalMcpServerItem[]
  | { servers?: ExternalMcpServerItem[]; items?: ExternalMcpServerItem[] }

type SingleServerResponse =
  | ExternalMcpServerItem
  | { server?: ExternalMcpServerItem }

const BASE = '/api/connectors/mcp-servers'

function normalizeTool(raw: Partial<ExternalMcpToolItem>): ExternalMcpToolItem {
  return {
    name: String(raw.name ?? ''),
    description: String(raw.description ?? ''),
    read_only: Boolean(raw.read_only),
    ...(raw.prefixed_name ? { prefixed_name: String(raw.prefixed_name) } : {}),
    ...(typeof raw.allowed === 'boolean' ? { allowed: raw.allowed } : {}),
  }
}

function normalizeServer(raw: ExternalMcpServerItem): ExternalMcpServerItem {
  const tools = Array.isArray(raw.tools) ? raw.tools.map(normalizeTool) : []
  return {
    id: Number(raw.id),
    name: String(raw.name ?? ''),
    slug: String(raw.slug ?? ''),
    transport: raw.transport === 'sse' ? 'sse' : 'streamable_http',
    url: String(raw.url ?? ''),
    auth_header_name: raw.auth_header_name ? String(raw.auth_header_name) : 'Authorization',
    has_auth_token: Boolean(raw.has_auth_token),
    enabled: Boolean(raw.enabled),
    tool_policy: raw.tool_policy === 'allow_all' ? 'allow_all' : 'read_only',
    tools,
    tool_count: typeof raw.tool_count === 'number' ? raw.tool_count : tools.length,
    ...(typeof raw.exposed_tool_count === 'number' ? { exposed_tool_count: raw.exposed_tool_count } : {}),
    last_status: raw.last_status ?? null,
    last_error: raw.last_error ?? null,
    last_synced_at: raw.last_synced_at ?? null,
  }
}

function unwrapServer(data: SingleServerResponse): ExternalMcpServerItem {
  if (data && typeof data === 'object' && 'server' in data && data.server) {
    return normalizeServer(data.server)
  }
  return normalizeServer(data as ExternalMcpServerItem)
}

export async function listExternalMcpServers(
  session?: ApiSessionScope,
): Promise<ExternalMcpServerItem[]> {
  const data = await apiFetch<ServerListResponse>(BASE, { quiet: true }, session)
  const list = Array.isArray(data)
    ? data
    : Array.isArray(data?.servers)
      ? data.servers
      : Array.isArray(data?.items)
        ? data.items
        : []
  return list.map(normalizeServer)
}

export async function createExternalMcpServer(
  payload: ExternalMcpServerCreatePayload,
  session?: ApiSessionScope,
): Promise<ExternalMcpServerItem> {
  const data = await apiFetch<SingleServerResponse>(
    BASE,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    session,
  )
  return unwrapServer(data)
}

export async function updateExternalMcpServer(
  id: number,
  patch: ExternalMcpServerPatchPayload,
  session?: ApiSessionScope,
): Promise<ExternalMcpServerItem> {
  const data = await apiFetch<SingleServerResponse>(
    `${BASE}/${id}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    },
    session,
  )
  return unwrapServer(data)
}

export async function deleteExternalMcpServer(
  id: number,
  session?: ApiSessionScope,
): Promise<{ ok: boolean }> {
  const data = await apiFetch<{ ok?: boolean; deleted?: boolean } | undefined>(
    `${BASE}/${id}`,
    { method: 'DELETE' },
    session,
  )
  if (!data) return { ok: true }
  return { ok: Boolean(data.ok ?? data.deleted ?? true) }
}

export async function syncExternalMcpServer(
  id: number,
  session?: ApiSessionScope,
): Promise<ExternalMcpServerItem> {
  const data = await apiFetch<SingleServerResponse>(
    `${BASE}/${id}/sync`,
    { method: 'POST' },
    session,
  )
  return unwrapServer(data)
}
