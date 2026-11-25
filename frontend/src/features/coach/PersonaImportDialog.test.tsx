// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { Provider as TooltipProvider } from '@radix-ui/react-tooltip'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useLocaleStore } from '../../i18n'
import { PersonaImportDialog } from './PersonaImportDialog'

const api = vi.hoisted(() => ({ checkPersonaCard: vi.fn(), previewPersonaCard: vi.fn(), savePersonaCard: vi.fn() }))
vi.mock('../../services/coachApi', () => api)
let host: HTMLDivElement
let root: Root
const close = vi.fn()
const saved = vi.fn()
const settle = async () => { await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)) }) }
const button = (text: string) => Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(b => b.textContent === text)!
const input = async (id: string, value: string) => {
  const node = document.getElementById(id) as HTMLInputElement | HTMLTextAreaElement
  const proto = node.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  await act(async () => {
    Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(node, value)
    node.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  useLocaleStore.getState().setLocale('zh-CN')
  api.checkPersonaCard.mockResolvedValue({ name: '鱼', removed: [{ text:'我会消失。',reason:'distress',field:'description' }], retained_sentences: 2, valid:true, first_mes:'你好' })
  api.previewPersonaCard.mockResolvedValue({ status:'skipped',first_mes:'你好',examples:null,preview_token:null })
  api.savePersonaCard.mockResolvedValue({ id:'cp_a',name:'鱼',active:true })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><PersonaImportDialog onClose={close} onSaved={saved} /></TooltipProvider>))
})
afterEach(() => { act(() => root.unmount()); host.remove(); useLocaleStore.getState().setLocale('zh-CN') })

it('requires text/name, counts Unicode characters, and rejects over 4000', async () => {
  expect(button('下一步：检查').disabled).toBe(true)
  await input('persona-name','鱼')
  await input('persona-text','😀'.repeat(4000))
  expect(button('下一步：检查').disabled).toBe(false)
  await input('persona-text','字'.repeat(4001))
  expect(button('下一步：检查').disabled).toBe(true)
  expect(document.body.textContent).toContain('最多 4000 字')
})
it('auto reads JSON names and reports removed sentences, keeping edits on back', async () => {
  const text = '{"spec":"chara_card_v2","data":{"name":"鱼","description":"轻快地说话"}}'
  await input('persona-text',text)
  expect((document.getElementById('persona-name') as HTMLInputElement).value).toBe('鱼')
  await act(async () => button('下一步：检查').click()); await settle()
  expect(document.querySelector('del')?.textContent).toBe('我会消失。')
  expect(document.body.textContent).toContain('卖惨')
  await act(async () => button('返回修改').click())
  expect((document.getElementById('persona-text') as HTMLTextAreaElement).value).toBe(text)
})
it('blocks a stripped card with fewer than 20 characters', async () => {
  api.checkPersonaCard.mockResolvedValue({name:'鱼',removed:[],retained_sentences:0,valid:false})
  await input('persona-name','鱼'); await input('persona-text','我会消失')
  await act(async () => button('下一步：检查').click()); await settle()
  expect(button('下一步：预览').disabled).toBe(true)
})
it('zero-model preview can be saved and activated only on explicit confirmation', async () => {
  await input('persona-name','鱼'); await input('persona-text','使用简短的句子，鼓励自己思考。')
  await act(async () => button('下一步：检查').click()); await settle()
  await act(async () => (document.querySelector('[role="checkbox"]') as HTMLButtonElement).click())
  await act(async () => button('下一步：预览').click()); await settle()
  expect(api.previewPersonaCard).toHaveBeenCalledWith('鱼','使用简短的句子，鼓励自己思考。',false,expect.any(AbortSignal))
  expect(api.savePersonaCard).not.toHaveBeenCalled()
  expect(document.body.textContent).toContain('AI')
  await act(async () => button('启用这个人格').click()); await settle()
  expect(api.savePersonaCard).toHaveBeenCalledWith('鱼','使用简短的句子，鼓励自己思考。',true,null)
  expect(saved).toHaveBeenCalledOnce(); expect(close).toHaveBeenCalledOnce()
})
it('discards stale previews after skipping a slow request', async () => {
  let finish!: (value: unknown) => void
  api.previewPersonaCard.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  await input('persona-name','鱼'); await input('persona-text','简短而温和的语气，给出具体小问题。')
  await act(async () => button('下一步：检查').click()); await settle()
  await act(async () => button('下一步：预览').click())
  expect(button('启用这个人格').disabled).toBe(true)
  await act(async () => button('跳过预览').click())
  await act(async () => finish({status:'ready',examples:{greeting:'stale',review:'stale'},preview_token:'bad'}))
  await act(async () => button('保存但先不用').click()); await settle()
  expect(api.savePersonaCard).toHaveBeenLastCalledWith('鱼','简短而温和的语气，给出具体小问题。',false,null)
  expect(document.body.textContent).not.toContain('stale')
})
it('limits regeneration to three extra attempts', async () => {
  api.previewPersonaCard.mockResolvedValue({status:'ready',first_mes:'',examples:{greeting:'你好',review:'先复习一张？'},preview_token:'signed'})
  await input('persona-name','鱼'); await input('persona-text','先问问题，引导思考，口语化地解释。')
  await act(async () => button('下一步：检查').click()); await settle()
  await act(async () => button('下一步：预览').click()); await settle()
  for (let i=0;i<3;i++) {
    const again = Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(b => b.textContent?.startsWith('换一组'))!
    await act(async () => again.click()); await settle()
  }
  expect(Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(b => b.textContent?.startsWith('换一组'))?.disabled).toBe(true)
  expect(api.previewPersonaCard).toHaveBeenCalledTimes(4)
})
