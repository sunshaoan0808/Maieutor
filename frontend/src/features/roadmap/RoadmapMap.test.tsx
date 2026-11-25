import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { RoadmapStage, RoadmapNode } from '../../services/learningRoadmapApi'
import { RoadmapMap } from './RoadmapMap'

const makeNode = (key: string, status: RoadmapNode['status'], due = false) => ({
  key, title: key, status, status_label: status, review_due: due,
  confirmed_prerequisites: key === 'Checkpoint' ? ['Tool Calling'] : [],
  suggested_prerequisites: [], blocked: false,
}) as unknown as RoadmapNode
const stages: RoadmapStage[] = [
  { key:'stage-1',title:'Agent 基础',objective:'学习工具',exit_criteria:'实测',status:'learning',
    nodes:[makeNode('Tool Calling','mastered'),makeNode('Schema','learning')] },
  { key:'stage-2',title:'Agent 工程',objective:'学习状态',exit_criteria:'工程验收',status:'not_started',
    nodes:[makeNode('Checkpoint','not_started',true)] },
]
let host: HTMLDivElement
let root: Root
let onSelect: (nodeKey: string, stageKey: string) => void
let oldWidth: PropertyDescriptor | undefined
let oldHeight: PropertyDescriptor | undefined
let oldObserver: typeof globalThis.ResizeObserver

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host=document.createElement('div')
  document.body.appendChild(host)
  root=createRoot(host)
  onSelect=vi.fn()
  oldWidth=Object.getOwnPropertyDescriptor(HTMLElement.prototype,'clientWidth')
  oldHeight=Object.getOwnPropertyDescriptor(HTMLElement.prototype,'clientHeight')
  oldObserver=globalThis.ResizeObserver
  Object.defineProperty(HTMLElement.prototype,'clientWidth',{configurable:true,get:()=>720})
  Object.defineProperty(HTMLElement.prototype,'clientHeight',{configurable:true,get:()=>590})
  class Observer {
    callback: ResizeObserverCallback
    constructor(cb: ResizeObserverCallback){this.callback=cb}
    observe(){this.callback([{contentRect:{width:720,height:590}} as ResizeObserverEntry],this as unknown as ResizeObserver)}
    disconnect(){}
    unobserve(){}
  }
  globalThis.ResizeObserver=Observer as unknown as typeof ResizeObserver
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  if(oldWidth)Object.defineProperty(HTMLElement.prototype,'clientWidth',oldWidth)
  if(oldHeight)Object.defineProperty(HTMLElement.prototype,'clientHeight',oldHeight)
  globalThis.ResizeObserver=oldObserver
})
async function render(){
  await act(async()=>root.render(<RoadmapMap stages={stages} selectedKey="Schema" currentKey="Schema" onSelect={onSelect}/>))
}
it('renders every node on the map without expanding stages; shows progress and due status',async()=>{
  await render()
  expect(host.querySelectorAll('button[aria-label*="节点，"]')).toHaveLength(3)
  expect(host.querySelectorAll('[aria-expanded]')).toHaveLength(0)
  expect(host.textContent).toContain('Agent 基础')
  expect(host.textContent).toContain('Agent 工程')
  expect(host.querySelector('button[data-due="true"]')?.textContent).toContain('Checkpoint')
  expect(host.querySelectorAll('path[class*="prerequisite"]')).toHaveLength(1)
  expect(host.textContent).toContain('建议学习顺序')
})
it('supports selecting next/previous nodes and zoom without rewriting any roadmap',async()=>{
  await render()
  const next=host.querySelector<HTMLButtonElement>('button[aria-label="下一个节点"]')!
  await act(async()=>next.click())
  expect(onSelect).toHaveBeenCalledWith('Checkpoint','stage-2')
  const world=host.querySelector<HTMLElement>('div[style*="scale"]')!
  const before=world.style.transform
  await act(async()=>host.querySelector<HTMLButtonElement>('button[aria-label="放大地图"]')!.click())
  expect(world.style.transform).not.toBe(before)
  expect(onSelect).toHaveBeenCalledTimes(1)
})
it('wheel zoom prevents page scrolling and updates map scale',async()=>{
  await render()
  const viewport=host.querySelector<HTMLElement>('[role="region"]')!
  const world=host.querySelector<HTMLElement>('div[style*="scale"]')!
  const before=world.style.transform
  const event=new WheelEvent('wheel',{bubbles:true,cancelable:true,deltaY:-120,clientX:250,clientY:200})
  await act(async()=>{viewport.dispatchEvent(event)})
  expect(event.defaultPrevented).toBe(true)
  expect(world.style.transform).not.toBe(before)
})
