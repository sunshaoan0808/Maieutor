import { act, createRef } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { Composer, type ComposerHandle } from './Composer'

const skills=vi.hoisted(()=>({getChatSkills:vi.fn()}))
const ai=vi.hoisted(()=>({getAllProviders:vi.fn(),AI_PROVIDERS_UPDATED_EVENT:'ai-providers-updated'}))
vi.mock('../../services/chatSkillsApi',()=>skills)
vi.mock('../../services/aiSettingsApi',()=>ai)
const catalog={items:[
  {id:'roadmap',command:'/roadmap',name:'路线规划',description:'规划路线',enabled:true},
  {id:'custom:7',command:'/interview',name:'模拟面试',description:'逐题问答',enabled:true},
  {id:'custom:8',command:'/disabled',name:'已停用',description:'不可调用',enabled:false},
],max_custom:30}
let root:Root
let host:HTMLDivElement
let queryClient:QueryClient
let composer: ReturnType<typeof createRef<ComposerHandle>>
const onSubmit=vi.fn().mockResolvedValue(true)
beforeEach(()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true})
  skills.getChatSkills.mockReset().mockResolvedValue(catalog)
  ai.getAllProviders.mockReset().mockResolvedValue([])
  onSubmit.mockReset().mockResolvedValue(true)
  host=document.createElement('div');document.body.appendChild(host)
  root=createRoot(host)
  composer=createRef<ComposerHandle>()
  queryClient=new QueryClient({defaultOptions:{queries:{retry:false}}})
})
afterEach(async()=>{await act(async()=>root.unmount());host.remove();queryClient.clear()})
async function render(conversationId = 1){
  await act(async()=>root.render(<QueryClientProvider client={queryClient}><TooltipProvider><Composer
    ref={composer} busy={false} streaming={false} onSubmit={onSubmit} onStop={vi.fn()} conversationId={conversationId}/></TooltipProvider></QueryClientProvider>))
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,30))})
}
async function type(value:string){
  const el=host.querySelector<HTMLTextAreaElement>('textarea')!
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value')?.set?.call(el,value)
    el.dispatchEvent(new Event('input',{bubbles:true}))
    el.dispatchEvent(new Event('change',{bubbles:true}))
  })
}
it('slash picker lists active custom Skills but not disabled commands',async()=>{
  await render()
  await type('/')
  expect(host.textContent).toContain('/interview')
  expect(host.textContent).toContain('/roadmap')
  expect(host.textContent).not.toContain('/disabled')
})
it('invoking a custom Skill sends its owner-scoped stable ID to chat, not its prompt text',async()=>{
  await render()
  await type('/')
  const choose=[...host.querySelectorAll<HTMLButtonElement>('button')].find(b=>b.textContent?.includes('/interview'))!
  expect(choose).toBeTruthy()
  await act(async()=>choose.click())
  expect(host.textContent).toContain('已启用 /interview')
  const send=host.querySelector<HTMLButtonElement>('button[aria-label="发送"]')!
  expect(send.disabled).toBe(false)
  await act(async()=>{send.click();await new Promise(r=>setTimeout(r,25))})
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
    skillId:'custom:7',
    text:'请帮我开始规划。',
  }))
})

async function key(key: string, options: KeyboardEventInit = {}) {
  await act(async () => {
    host.querySelector('textarea')!.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...options }))
  })
}

it('navigates the picker, blocks composing Enter and sends the selected Skill once', async () => {
  await render()
  await type('/')
  await key('ArrowDown')
  await key('Enter', { isComposing: true })
  expect(host.querySelector('button[data-active]')?.textContent).toContain('/interview')
  expect(onSubmit).not.toHaveBeenCalled()
  await key('Enter')
  expect(host.textContent).toContain('已启用 /interview')
  expect(onSubmit).not.toHaveBeenCalled()
  await type('说说异常处理')
  await key('Enter', { shiftKey: true })
  expect(onSubmit).not.toHaveBeenCalled()
  await key('Enter')
  expect(onSubmit).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ skillId: 'custom:7', text: '说说异常处理' }))
})

it('dismisses the picker with Escape without changing the query', async () => {
  await render()
  await type('/ro')
  await key('Escape')
  expect(host.querySelector('[aria-label="选择聊天 Skill"]')).toBeNull()
  expect(host.querySelector('textarea')?.value).toBe('/ro')
  expect(onSubmit).not.toHaveBeenCalled()
})

it('appends once, supports undo and retains manual text after a failed send', async () => {
  await render()
  await type('我的草稿')
  await act(async () => {
    expect(composer.current?.appendDraft('Q1\n我的回答', 'source')).toBe(true)
    expect(composer.current?.appendDraft('Q1\n我的回答', 'source')).toBe(false)
  })
  const input = host.querySelector('textarea')!
  expect(input.value).toBe('我的草稿\n\nQ1\n我的回答')
  expect(document.activeElement).toBe(input)
  await key('z', { ctrlKey: true })
  expect(input.value).toBe('我的草稿')
  onSubmit.mockResolvedValueOnce(false)
  await key('Enter')
  expect(input.value).toBe('我的草稿')
  await render(2)
  expect(input.value).toBe('')
})

