import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const api=vi.hoisted(()=>({getChatSkills:vi.fn(),createChatSkill:vi.fn(),updateChatSkill:vi.fn(),deleteChatSkill:vi.fn()}))
vi.mock('../../../services/chatSkillsApi',()=>api)
import { SkillsSection } from './SkillsSection'

const builtin={id:'roadmap',command:'/roadmap',slug:'roadmap',name:'路线规划',
  description:'路线草案预览',instructions:'多轮规划',source:'builtin',enabled:true,revision:1}
const custom={id:'custom:7',command:'/interview',slug:'interview',name:'面试练习',
  description:'AI 应用面试',instructions:'逐题模拟真实岗位面试',source:'custom',enabled:true,revision:3}

let host:HTMLDivElement
let root:Root
let client:QueryClient
beforeEach(()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true})
  api.getChatSkills.mockReset().mockResolvedValue({items:[builtin,custom],max_custom:30})
  api.createChatSkill.mockReset().mockResolvedValue(custom)
  api.updateChatSkill.mockReset().mockResolvedValue({...custom,revision:4,enabled:false})
  api.deleteChatSkill.mockReset().mockResolvedValue({deleted:true})
  host=document.createElement('div')
  document.body.appendChild(host)
  root=createRoot(host)
  client=new QueryClient({defaultOptions:{queries:{retry:false}}})
})
afterEach(async()=>{await act(async()=>root.unmount());host.remove();client.clear()})
async function render(){
  await act(async()=>root.render(<QueryClientProvider client={client}><SkillsSection/></QueryClientProvider>))
  await act(async()=>{await new Promise(r=>setTimeout(r,30))})
}
function button(text:string){
  const element=[...document.querySelectorAll<HTMLButtonElement>('button')].find(e=>e.textContent?.includes(text))
  if(!element)throw Error('Missing button '+text)
  return element
}
it('renders builtin and editable user-owned cards with independent status',async()=>{
  await render()
  expect(host.textContent).toContain('/roadmap')
  expect(host.textContent).toContain('/interview')
  expect(host.textContent).toContain('内置')
  expect(host.textContent).toContain('我创建的 Skill')
  await act(async()=>{button('停用').click();await new Promise(r=>setTimeout(r,30))})
  expect(api.updateChatSkill).toHaveBeenCalledWith(7,{expected_revision:3,enabled:false})
})
it('opens local creation form and never exposes script execution controls',async()=>{
  await render()
  await act(async()=>button('创建 Skill').click())
  expect(host.textContent).toContain('执行指令（不支持脚本）')
  expect(host.querySelector('input[placeholder="interview"]')).toBeTruthy()
  expect(host.querySelector('textarea')).toBeTruthy()
  expect(host.textContent).toContain('数据写入仍由原有界面确认')
})
