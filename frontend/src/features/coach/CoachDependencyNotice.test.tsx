// @vitest-environment jsdom
import { act, StrictMode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { CoachDependencyNotice } from './CoachDependencyNotice'
import { qk } from '../../app/queryClient'

const api=vi.hoisted(() => ({getCoachPreferences:vi.fn(),acknowledgeDependencyNotice:vi.fn()}))
vi.mock('../../services/coachApi',()=>api)
let root: Root
let host: HTMLDivElement
let client: QueryClient
const settle=async () => { await act(async () => { await new Promise(resolve => setTimeout(resolve,10)) }) }
const button=(text:string)=>Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(b=>b.textContent===text)!
function Location() {return <span data-location>{useLocation().pathname}</span>}
async function render(id=1,strict=false) {
  const content=<QueryClientProvider client={client}><MemoryRouter><CoachDependencyNotice userId={id}/><Location /></MemoryRouter></QueryClientProvider>
  await act(async () => root.render(strict?<StrictMode>{content}</StrictMode>:content));await settle();await settle()
}
beforeEach(()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true})
  vi.clearAllMocks()
  api.getCoachPreferences.mockResolvedValue({dependency_notice_due:true})
  api.acknowledgeDependencyNotice.mockResolvedValue({show:true})
  host=document.createElement('div');document.body.append(host);root=createRoot(host)
  client=new QueryClient({defaultOptions:{queries:{retry:false,gcTime:Infinity}}})
})
afterEach(()=>{act(()=>root.unmount());host.remove();client.clear()})
it('claims once in StrictMode, shows the gentle notice, and dismisses without repeating',async()=>{
  await render(1,true)
  expect(api.acknowledgeDependencyNotice).toHaveBeenCalledOnce()
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('学习记录')
  await act(async()=>button('知道了').click())
  expect(document.querySelector('[role="dialog"]')).toBeNull()
  expect(client.getQueryData<{dependency_notice_due:boolean}>(qk.coachPreferences)?.dependency_notice_due).toBe(false)
})
it('does not show when server evidence says no notice or another client already claimed',async()=>{
  api.getCoachPreferences.mockResolvedValue({dependency_notice_due:false})
  await render()
  expect(api.acknowledgeDependencyNotice).not.toHaveBeenCalled()
  expect(document.querySelector('[role="dialog"]')).toBeNull()
  api.getCoachPreferences.mockResolvedValue({dependency_notice_due:true})
  api.acknowledgeDependencyNotice.mockResolvedValue({show:false})
  await act(async()=>{await client.invalidateQueries({queryKey:qk.coachPreferences})});await settle()
  expect(document.querySelector('[role="dialog"]')).toBeNull()
})
it('offers retry after failure without pretending the server acknowledged',async()=>{
  api.acknowledgeDependencyNotice.mockRejectedValueOnce(new Error('offline'))
  await render()
  expect(document.body.textContent).toContain('没能读取休息建议')
  expect(client.getQueryData<{dependency_notice_due:boolean}>(qk.coachPreferences)?.dependency_notice_due).toBe(true)
  await act(async()=>button('重试').click());await settle()
  expect(api.acknowledgeDependencyNotice).toHaveBeenCalledTimes(2)
  await act(async()=>button('去今天页').click())
  expect(document.querySelector('[data-location]')?.textContent).toBe('/today')
})
it('ignores an old account response after switching accounts',async()=>{
  let finish!:(value:{show:boolean})=>void
  api.acknowledgeDependencyNotice.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
  await render(1)
  api.getCoachPreferences.mockResolvedValue({dependency_notice_due:false})
  await act(async()=>client.setQueryData(qk.coachPreferences,{dependency_notice_due:false}))
  await render(2)
  await act(async()=>finish({show:true}));await settle()
  expect(document.querySelector('[role="dialog"]')).toBeNull()
})
