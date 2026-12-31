/**
 * 前端工程没装 @types/node（浏览器项目，装了会把 DOM 全局搞乱）。
 * 这里只给「真书验收」测试用到的几个 node API 补最小声明，
 * 运行时由 vite/vitest 解析真实模块。
 */

declare module 'node:fs' {
  export function readFileSync(path: string): Uint8Array
}

declare module 'node:path' {
  export function basename(path: string): string
}

declare const process: { env: Record<string, string | undefined> }
