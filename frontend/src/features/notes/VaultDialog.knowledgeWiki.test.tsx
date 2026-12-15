import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { VaultDialog } from './NotePanels'
import { syncKnowledgeWikiVault, type KnowledgeWikiVaultSyncResult } from '../../services/obsidianImportApi'
import { toast } from '../../ui/toast'

vi.mock('../../sync/SyncEngine', () => ({
  syncEngine: { syncAll: vi.fn() },
}))

vi.mock('../../services/obsidianImportApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/obsidianImportApi')>()
  return {
    ...actual,
    syncObsidianVault: vi.fn(),
    syncKnowledgeWikiVault: vi.fn(),
  }
})

const wikiResult = (dryRun: boolean): KnowledgeWikiVaultSyncResult => ({
  vault_dir: '/tmp/vault/Maieutor-Wiki',
  dry_run: dryRun,
  created: 3,
  updated: 2,
  skipped: 5,
  stale: 1,
  files: [
    { path: 'index.md', action: 'created' },
    { path: 'concepts/a.md', action: 'updated' },
    { path: 'concepts/b.md', action: 'skipped' },
  ],
})

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  vi.clearAllMocks()
})

afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  vi.restoreAllMocks()
})

function buttons() {
  return Array.from(document.querySelectorAll('button'))
}

function buttonByText(text: string) {
  return buttons().find(b => b.textContent?.replace(/\s+/g, ' ').trim() === text) as HTMLButtonElement | undefined
}

function setInputValue(id: string, value: string) {
  const input = document.getElementById(id) as HTMLInputElement
  expect(input).toBeTruthy()
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!
  act(() => {
    setter.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

async function renderDialog() {
  await act(async () => {
    root.render(<VaultDialog open onOpenChange={() => {}} />)
  })
}

async function clickButton(text: string) {
  const btn = buttonByText(text)
  expect(btn).toBeTruthy()
  await act(async () => {
    btn!.click()
    await Promise.resolve()
    await Promise.resolve()
  })
}

it('previews knowledge wiki write-back with the path and subdir, and shows the summary', async () => {
  const syncWikiMock = vi.mocked(syncKnowledgeWikiVault)
  syncWikiMock.mockResolvedValue(wikiResult(true))
  const successSpy = vi.spyOn(toast, 'success').mockImplementation(() => '')
  const errorSpy = vi.spyOn(toast, 'error').mockImplementation(() => '')

  await renderDialog()
  setInputValue('vault-path', '/tmp/vault')
  await clickButton('预览回写')

  expect(syncWikiMock).toHaveBeenCalledTimes(1)
  expect(syncWikiMock).toHaveBeenCalledWith({
    vault_path: '/tmp/vault',
    subdir: 'Maieutor-Wiki',
    dry_run: true,
  })
  expect(errorSpy).not.toHaveBeenCalled()
  expect(successSpy).toHaveBeenCalledWith('预览完成：新增 3，更新 2，跳过 5')
  expect(document.body.textContent).toContain('预览结果（尚未写入）')
  expect(document.body.textContent).toContain('新增 3')
  expect(document.body.textContent).toContain('更新 2')
  expect(document.body.textContent).toContain('跳过 5')
  expect(document.body.textContent).toContain('未关联旧文件 1')
})

it('writes knowledge wiki back to the vault with dry_run false, shows the summary and toasts', async () => {
  const syncWikiMock = vi.mocked(syncKnowledgeWikiVault)
  syncWikiMock.mockResolvedValue(wikiResult(false))
  const successSpy = vi.spyOn(toast, 'success').mockImplementation(() => '')
  const errorSpy = vi.spyOn(toast, 'error').mockImplementation(() => '')

  await renderDialog()
  setInputValue('vault-path', '/tmp/vault')
  setInputValue('vault-wiki-subdir', 'Custom-Wiki')
  await clickButton('回写到 Vault')

  expect(syncWikiMock).toHaveBeenCalledTimes(1)
  expect(syncWikiMock).toHaveBeenCalledWith({
    vault_path: '/tmp/vault',
    subdir: 'Custom-Wiki',
    dry_run: false,
  })
  expect(errorSpy).not.toHaveBeenCalled()
  expect(successSpy).toHaveBeenCalledWith('知识 Wiki 已回写：新增 3，更新 2，跳过 5')
  expect(document.body.textContent).toContain('已回写到 Vault')
  expect(document.body.textContent).toContain('新增 3')
  expect(document.body.textContent).toContain('更新 2')
  expect(document.body.textContent).toContain('跳过 5')
  expect(document.body.textContent).toContain('未关联旧文件 1')
})

it('disables both knowledge wiki buttons when the vault path is empty', async () => {
  await renderDialog()
  const preview = buttonByText('预览回写')!
  const write = buttonByText('回写到 Vault')!
  expect(preview).toBeTruthy()
  expect(write).toBeTruthy()
  expect(preview.disabled).toBe(true)
  expect(write.disabled).toBe(true)

  setInputValue('vault-path', '   ')
  expect(buttonByText('预览回写')!.disabled).toBe(true)
  expect(buttonByText('回写到 Vault')!.disabled).toBe(true)

  setInputValue('vault-path', '/tmp/vault')
  expect(buttonByText('预览回写')!.disabled).toBe(false)
  expect(buttonByText('回写到 Vault')!.disabled).toBe(false)
})

it('reports a failed write-back as an error without showing a success summary', async () => {
  const syncWikiMock = vi.mocked(syncKnowledgeWikiVault)
  syncWikiMock.mockResolvedValue(null)
  const successSpy = vi.spyOn(toast, 'success').mockImplementation(() => '')
  const errorSpy = vi.spyOn(toast, 'error').mockImplementation(() => '')

  await renderDialog()
  setInputValue('vault-path', '/tmp/vault')
  await clickButton('回写到 Vault')

  expect(syncWikiMock).toHaveBeenCalledWith({
    vault_path: '/tmp/vault',
    subdir: 'Maieutor-Wiki',
    dry_run: false,
  })
  expect(errorSpy).toHaveBeenCalledWith('回写失败，请检查路径和后端连接')
  expect(successSpy).not.toHaveBeenCalled()
  expect(document.body.textContent).not.toContain('已回写到 Vault')
})
