import type { OAuthScope } from '../../services/oauthApi'

/** What a permission lets the connected app do, in the user's words. */
export function scopeText(scope: OAuthScope): string {
  if (scope.scope === 'mnemox.read') return '读取你的学习资料、笔记、记忆和学习状态'
  if (scope.scope === 'mnemox.sync') return '把聊天同步到 Mnemox，并按你的设置沉淀为待确认的学习记忆'
  return scope.description
}

export function scopeShort(scope: OAuthScope): string {
  if (scope.scope === 'mnemox.read') return '读取学习数据'
  if (scope.scope === 'mnemox.sync') return '同步聊天'
  return scope.scope
}

export function lifetimeLabel(days: number): string {
  return `${days} 天`
}
