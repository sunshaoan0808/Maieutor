// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { Provider as TooltipProvider } from '@radix-ui/react-tooltip'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { PersonaActions } from './PersonaActions'
const api=vi.hoisted(()=>({deletePersona:vi.fn(),getPersonaDetail:vi.fn(),regeneratePersona:vi.fn(),renamePersona:vi.fn()}))
vi.mock('../../services/coachApi',()=>api)
let root:Root
let host:HTMLDivElement
const changed=vi.fn()
const settle=async()=>{await act(async()=>{await new Promise(resolve=>setTimeout(resolve,10))})}
const button=(label:string)=>Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(b=>b.textContent===label)!
async function menu(label:string) {
 const trigger=host.querySelector('button')!
 await act(async()=>trigger.dispatchEvent(new MouseEvent('pointerdown',{bubbles:true,button:0})))
 await settle()
 const item=Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]')).find(node=>node.textContent===label)!
 await act(async()=>item.click());await settle()
}
beforeEach(async()=>{
 Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true})
 vi.clearAllMocks()
 api.deletePersona.mockResolvedValue({deleted:true})
 api.renamePersona.mockResolvedValue({name:'新鱼'})
 api.getPersonaDetail.mockResolvedValue({check_report:{removed:[{text:'我会消失',reason:'distress',field:'description'}],retained_sentences:3}})
 host=document.createElement('div');document.body.append(host);root=createRoot(host)
 await act(async()=>root.render(<TooltipProvider><PersonaActions persona={{id:'cp_test',name:'鱼',source:'imported',intro:'',sample:'',greeting:'',active:true,is_default:false}} onChanged={changed}/></TooltipProvider>))
})
afterEach(()=>{act(()=>root.unmount());host.remove()})
it('requires confirmation before deleting an active import and explains the fallback',async()=>{
 await menu('删除')
 expect(document.body.textContent).toContain('温和前辈')
 expect(api.deletePersona).not.toHaveBeenCalled()
 await act(async()=>button('确认删除').click());await settle()
 expect(api.deletePersona).toHaveBeenCalledWith('cp_test')
 expect(changed).toHaveBeenCalledOnce()
})
it('renames through the owner-scoped API and keeps a failure recoverable',async()=>{
 api.renamePersona.mockRejectedValueOnce(new Error('offline'))
 await menu('重命名')
 const input=document.querySelector<HTMLInputElement>('input')!
 await act(async()=>{
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')!.set!.call(input,'新鱼')
  input.dispatchEvent(new Event('input',{bubbles:true}))
 })
 await act(async()=>button('保存').click());await settle()
 expect(document.querySelector('[role="dialog"]')).not.toBeNull()
 expect(document.body.textContent).toContain('操作失败')
 await act(async()=>button('保存').click());await settle()
 expect(api.renamePersona).toHaveBeenLastCalledWith('cp_test','新鱼')
 expect(changed).toHaveBeenCalledOnce()
})
it('reopens the stored removal report instead of losing the removed sentences',async()=>{
 await menu('查看检查结果')
 expect(api.getPersonaDetail).toHaveBeenCalledWith('cp_test')
 expect(document.querySelector('del')?.textContent).toBe('我会消失')
 expect(document.body.textContent).toContain('保留了 3 句')
})
