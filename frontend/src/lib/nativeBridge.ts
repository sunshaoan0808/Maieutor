/*
 * 原生壳桥接的唯一入口。
 * Web 端没有注入时所有方法都必须保持安静：postNative 返回 false，不抛错。
 */

export const NATIVE_BRIDGE_NAME = 'MaieutorNative'

export interface NativeBridgeMessage {
  type: string
  data?: unknown
}

type NativeBridge = {
  postMessage(json: string): void
}

declare global {
  interface Window {
    MaieutorNative?: NativeBridge
  }
}

const MAX_TYPE_LENGTH = 64
let requestSeq = 0

function nextRequestId(): string {
  requestSeq += 1
  return `${Date.now().toString(36)}-${requestSeq.toString(36)}`
}

/** 原生壳是否注入了消息通道。 */
export function hasNativeBridge(): boolean {
  return typeof window !== 'undefined'
    && typeof window.MaieutorNative?.postMessage === 'function'
}

/** 是否运行在桌面原生壳内：优先看桥，其次看 UA 标记。 */
export function isNativeShell(): boolean {
  if (hasNativeBridge()) return true
  return typeof navigator !== 'undefined' && /\bMaieutorThin\b/.test(navigator.userAgent)
}

/** 向原生壳发一条消息；无桥、类型非法或发送失败时返回 false 且不抛错。 */
export function postNative(type: string, data?: unknown): boolean {
  if (typeof type !== 'string' || type.length === 0 || type.length > MAX_TYPE_LENGTH) return false
  if (!hasNativeBridge()) return false
  const payload = {
    type,
    ver: 1,
    reqId: nextRequestId(),
    ...(data !== undefined ? { data } : {}),
  }
  try {
    window.MaieutorNative!.postMessage(JSON.stringify(payload))
    return true
  } catch {
    return false
  }
}

/** 监听原生壳经 `maieutor:native` CustomEvent 回传的消息，返回解绑函数。 */
export function onNative(handler: (msg: NativeBridgeMessage) => void): () => void {
  if (typeof window === 'undefined') return () => {}
  const listener = (event: Event) => {
    const detail = (event as CustomEvent<NativeBridgeMessage | undefined>).detail
    if (!detail || typeof detail.type !== 'string') return
    if (detail.type.length === 0 || detail.type.length > MAX_TYPE_LENGTH) return
    handler({ type: detail.type, data: detail.data })
  }
  window.addEventListener('maieutor:native', listener)
  return () => window.removeEventListener('maieutor:native', listener)
}
