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
afterEach(async()=>{
  await act(async()=>root.unmount());host.remove();queryClient.clear()
  for (const k of Object.keys(localStorage)) {
    if (k.startsWith('mx_composer_draft:')) localStorage.removeItem(k)
  }
})
async function render(conversationId: number | null = 1, busy = false){
  await act(async()=>root.render(<QueryClientProvider client={queryClient}><TooltipProvider><Composer
    ref={composer} busy={busy} streaming={busy} onSubmit={onSubmit} onStop={vi.fn()} conversationId={conversationId}/></TooltipProvider></QueryClientProvider>))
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

it('keeps /quiz structured with a topic or the current context, without a planning prompt', async () => {
  skills.getChatSkills.mockResolvedValueOnce({ items: [{ id: 'quiz', command: '/quiz', name: '递进自测', enabled: true }] })
  await render()
  await type('/quiz 一道质数单选题')
  await key('Enter')
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ skillId: 'quiz', text: '一道质数单选题' }))
  await key('Enter')
  expect(onSubmit).toHaveBeenLastCalledWith(expect.objectContaining({ skillId: 'quiz', text: expect.stringContaining('出题') }))
})

it('sends /mindmap as a product action instead of a missing skill', async () => {
  await render()
  await type('/mindmap 质数')
  await key('Enter')
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ action: 'mindmap', text: '质数' }))
  expect(onSubmit.mock.calls[0][0].skillId).toBeUndefined()
})

it('keeps the owner’s custom /mindmap command separate from the local shortcut', async () => {
  skills.getChatSkills.mockResolvedValueOnce({ items: [{ id: 'custom:8', command: '/mindmap', name: '自选方法', enabled: true }] })
  await render()
  await type('/mindmap 质数')
  await key('Enter')
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ skillId: 'custom:8', text: '质数' }))
  expect(onSubmit.mock.calls[0][0].action).toBeUndefined()
})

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

it('continues keyboard selection from the hovered command and ignores held Enter after selection', async () => {
  await render()
  await type('/')
  const input = host.querySelector('textarea')!
  const interview = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('/interview'))!
  await act(async () => {
    input.focus()
    interview.dispatchEvent(new MouseEvent('pointermove', { bubbles: true }))
  })
  expect(host.querySelector('button[data-active]')).toBe(interview)
  expect(document.activeElement).toBe(input)
  await key('ArrowUp')
  await key('Enter')
  expect(host.textContent).toContain('已启用 /roadmap')
  await key('Enter', { repeat: true })
  expect(onSubmit).not.toHaveBeenCalled()
})

it('opens the methods on Enter when every available command is collapsed', async () => {
  skills.getChatSkills.mockResolvedValueOnce({ items: [] })
  await render()
  await type('/')
  expect(host.textContent).not.toContain('/mindmap')
  await key('Enter')
  expect(host.querySelector('button[data-active]')?.textContent).toContain('/mindmap')
  await key('Enter')
  expect(host.textContent).toContain('已启用 /mindmap')
  expect(onSubmit).not.toHaveBeenCalled()
})

it('respects an active IME session even when keydown lacks the composing flag', async () => {
  await render()
  const input = host.querySelector('textarea')!
  await act(async () => { input.dispatchEvent(new Event('compositionstart', { bubbles: true })) })
  await type('拼音')
  await key('Enter')
  expect(onSubmit).not.toHaveBeenCalled()
  await act(async () => { input.dispatchEvent(new Event('compositionend', { bubbles: true })) })
  await key('Enter')
  expect(onSubmit).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ text: '拼音' }))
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
  await render(1)
  expect(input.value).toBe('我的草稿')
  localStorage.removeItem('mx_composer_draft:anon:main:c1')
})


it('exposes the liquid reasoning effort slider in the model popover and submits the chosen level', async () => {
  const previous = localStorage.getItem('mx_chat_depth_level')
  try {
    localStorage.setItem('mx_chat_depth_level', '2')
    await render()
    const trigger = host.querySelector<HTMLButtonElement>('button[aria-label^="聊天模型"]')!
    expect(trigger.getAttribute('aria-label')).toBe('聊天模型：自动选择模型 · 思考强度：深入')
    expect(trigger.textContent).toContain('自动选择模型')
    expect(trigger.textContent).toContain('high')
    await act(async () => { trigger.click() })
    expect(document.body.textContent).toContain('思考强度')
    expect(document.body.textContent).not.toContain('展示预览')
    const xhighStop = Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(
      btn => btn.textContent?.trim() === 'xhigh',
    )!
    expect(xhighStop).toBeTruthy()
    await act(async () => { xhighStop.click() })
    expect(localStorage.getItem('mx_chat_depth_level')).toBe('3')
    expect(trigger.textContent).toContain('xhigh')
    const maxStop = Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(
      btn => btn.textContent?.trim() === 'max',
    )!
    expect(maxStop).toBeTruthy()
    await act(async () => { maxStop.click() })
    expect(localStorage.getItem('mx_chat_depth_level')).toBe('4')
    expect(trigger.textContent).toContain('max')
    await type('解释贝叶斯定理')
    await act(async () => host.querySelector<HTMLButtonElement>('button[aria-label="发送"]')!.click())
    expect(onSubmit).toHaveBeenCalled()
    expect(onSubmit.mock.calls[0][0].text).toBe('解释贝叶斯定理')
    expect(onSubmit.mock.calls[0][0].reasoningEffort).toBe('max')
  } finally {
    if (previous === null) localStorage.removeItem('mx_chat_depth_level')
    else localStorage.setItem('mx_chat_depth_level', previous)
  }
})

it('supports Enter to enqueue, Ctrl+Enter to steer while streaming, and renders queue controls', async () => {
  const onEnqueue = vi.fn().mockReturnValue(true)
  const onSteer = vi.fn().mockResolvedValue(true)
  const onSteerQueued = vi.fn()
  const onRemoveQueued = vi.fn()
  const onPromoteQueued = vi.fn()

  await act(async () =>
    root.render(
      <QueryClientProvider client={queryClient}>
        <TooltipProvider>
          <Composer
            ref={composer}
            busy
            streaming
            onSubmit={onSubmit}
            onStop={vi.fn()}
            onEnqueue={onEnqueue}
            onSteer={onSteer}
            onSteerQueued={onSteerQueued}
            onPromoteQueued={onPromoteQueued}
            onRemoveQueued={onRemoveQueued}
            queue={[
              { id: 'q1', text: '排队问题一' },
              { id: 'q2', text: '排队问题二' },
            ]}
            conversationId={1}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    ),
  )
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) })

  // Queue tray is rendered with both items
  expect(host.textContent).toContain('待发送队列 · 2')
  expect(host.textContent).toContain('排队问题一')
  expect(host.textContent).toContain('排队问题二')

  // Enter while streaming queues and clears composer
  await type('提前准备的下一题')
  expect(host.querySelector('button[aria-label="加入发送队列"]')).not.toBeNull()
  expect(host.querySelector('button[aria-label="插队发送"]')).not.toBeNull()
  await key('Enter')
  expect(onEnqueue).toHaveBeenCalledWith(expect.objectContaining({ text: '提前准备的下一题' }))
  expect(host.querySelector('textarea')!.value).toBe('')

  // Ctrl+Enter while streaming triggers steer immediately and clears composer
  await type('方向偏了，请改用表格')
  await key('Enter', { ctrlKey: true })
  expect(onSteer).toHaveBeenCalledWith(expect.objectContaining({ text: '方向偏了，请改用表格' }))
  expect(host.querySelector('textarea')!.value).toBe('')

  // Clicking steer on a queued item invokes onSteerQueued
  await act(async () => {
    host.querySelector<HTMLButtonElement>('button[aria-label="立即插队发送：排队问题一"]')?.click()
  })
  expect(onSteerQueued).toHaveBeenCalledWith('q1')

  // Clicking edit pulls item back into composer and removes it from queue
  await act(async () => {
    host.querySelector<HTMLButtonElement>('button[aria-label="编辑排队消息：排队问题二"]')?.click()
  })
  expect(onRemoveQueued).toHaveBeenCalledWith('q2')
  expect(host.querySelector('textarea')!.value).toBe('排队问题二')
})

it('renders multi-quote cards with per-quote comment inputs and allows Enter submit with empty main box', async () => {
  const onUpdateQuoteComment = vi.fn()
  const onRemoveQuote = vi.fn()
  const onClearQuotes = vi.fn()

  await act(async () =>
    root.render(
      <QueryClientProvider client={queryClient}>
        <TooltipProvider>
          <Composer
            ref={composer}
            busy={false}
            streaming={false}
            onSubmit={onSubmit}
            onStop={vi.fn()}
            quotes={[
              { id: 'r1', excerpt: '引用段落一', comment: '针对第一段的说明' },
              { id: 'r2', excerpt: '引用段落二', comment: '针对第二段的说明' },
            ]}
            onUpdateQuoteComment={onUpdateQuoteComment}
            onRemoveQuote={onRemoveQuote}
            onClearQuotes={onClearQuotes}
            conversationId={1}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    ),
  )
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)) })

  expect(host.textContent).toContain('已引用 2 段')
  expect(host.textContent).toContain('引用段落一')
  expect(host.textContent).toContain('引用段落二')

  // Send button is enabled even though main textarea is empty
  const sendBtn = host.querySelector<HTMLButtonElement>('button[aria-label="发送"]')!
  expect(sendBtn.disabled).toBe(false)

  // Typing inside quote 2 comment fires onUpdateQuoteComment
  const quote2Input = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="针对引用 2 的补充说明"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set?.call(quote2Input, '修改后的说明')
    quote2Input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(onUpdateQuoteComment).toHaveBeenCalledWith('r2', '修改后的说明')

  // Pressing Enter inside quote 2 comment submits directly without injecting placeholder skill text
  await act(async () => {
    quote2Input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
  })
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ text: '' }))
})

it('dims unavailable models in the chat picker and resets selection when AI settings dispatches resetChatModel', async () => {
  ai.getAllProviders.mockResolvedValue([
    {
      provider_name: 'xyleisure',
      display_name: 'XY Relay',
      api_protocol: 'chat_completions',
      api_key_masked: 'sk-****1234',
      base_url: 'https://relay.example/v1',
      model: 'gemini-4-neon-xhigh',
      available_models: ['gemini-4-neon-xhigh', 'gemini-4-neon'],
      model_statuses: {
        'gemini-4-neon-xhigh': { status: 'unavailable', reason: 'model_not_found' },
      },
      is_active: true,
      enabled: true,
    },
  ])
  localStorage.setItem('chat_model_override', 'xyleisure::gemini-4-neon')
  try {
    await render()
    const trigger = host.querySelector<HTMLButtonElement>('button[aria-label^="聊天模型"]')!
    expect(trigger.textContent).toContain('gemini-4-neon')

    await act(async () => { trigger.click() })
    const unavailableItem = [...document.body.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
      .find(el => el.textContent?.includes('gemini-4-neon-xhigh'))!
    const healthyItem = [...document.body.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
      .find(el => el.textContent?.includes('gemini-4-neon') && !el.textContent?.includes('xhigh'))!
    expect(unavailableItem.dataset.unavailable).toBe('true')
    expect(unavailableItem.textContent).toContain('当前不可用')
    expect(healthyItem.dataset.unavailable).toBeUndefined()

    await act(async () => {
      window.dispatchEvent(new CustomEvent(ai.AI_PROVIDERS_UPDATED_EVENT, { detail: { resetChatModel: true } }))
      await Promise.resolve()
    })
    expect(trigger.textContent).toContain('自动选择模型')
    expect(localStorage.getItem('chat_model_override')).toBe('__route__')
  } finally {
    localStorage.removeItem('chat_model_override')
  }
})

it('omits verbose footer disclaimer and provides direct one-click image upload', async () => {
  await render()
  expect(host.textContent).not.toContain('回答会标注参考来源')
  expect(host.querySelector('button[aria-label="关闭本轮联网搜索"], button[aria-label="开启本轮联网搜索"]')).toBeNull()

  const uploadBtn = host.querySelector<HTMLButtonElement>('button[aria-label="上传图片"]')!
  expect(uploadBtn).not.toBeNull()
  const fileInput = host.querySelector<HTMLInputElement>('input[type="file"]')!
  const clickSpy = vi.spyOn(fileInput, 'click').mockImplementation(() => {})
  try {
    await act(async () => { uploadBtn.click() })
    expect(clickSpy).toHaveBeenCalledTimes(1)
  } finally {
    clickSpy.mockRestore()
  }
})

it('collapses built-in methodology skills under a toggle on bare slash and reveals matches when typing', async () => {
  skills.getChatSkills.mockResolvedValueOnce({
    items: [
      { id: 'roadmap', command: '/roadmap', name: '路线规划', description: '规划路线', enabled: true },
      { id: 'feynman', command: '/feynman', name: '费曼检验', description: '用自己的话讲清', enabled: true },
      { id: 'socratic', command: '/socratic', name: '苏格拉底追问', description: '逐步提问', enabled: true },
      { id: 'custom:7', command: '/interview', name: '模拟面试', description: '逐题问答', enabled: true },
    ],
    max_custom: 30,
  })
  await render()
  await type('/')
  const picker = host.querySelector('[aria-label="选择聊天 Skill"]')!
  expect(picker.textContent).toContain('/roadmap')
  expect(picker.textContent).toContain('/interview')
  expect(picker.textContent).not.toContain('/feynman')
  expect(picker.textContent).not.toContain('/socratic')

  const toggle = [...picker.querySelectorAll<HTMLButtonElement>('button')].find(btn =>
    btn.textContent?.includes('学习方法指令'),
  )!
  expect(toggle).toBeTruthy()
  await act(async () => { toggle.click() })
  expect(picker.textContent).toContain('/feynman')
  expect(picker.textContent).toContain('/socratic')

  // Typing a prefix auto-matches methodology skills without needing the toggle
  await type('/fey')
  expect(host.querySelector('[aria-label="选择聊天 Skill"]')?.textContent).toContain('/feynman')
})

it('overwrites an existing QuestionSetCard draft in-place when answers change without duplicating text', async () => {
  await render()
  await type('附注：请重点看第 2 题')
  await act(async () => {
    expect(composer.current?.appendDraft('1. A. 特征值', 'card-1')).toBe(true)
  })
  await act(async () => {
    expect(composer.current?.appendDraft('1. A. 特征值', 'card-1')).toBe(false)
  })
  await act(async () => {
    expect(composer.current?.appendDraft('1. B. 行列式', 'card-1')).toBe(true)
  })
  const input = host.querySelector('textarea')!
  expect(input.value).toBe('附注：请重点看第 2 题\n\n1. B. 行列式')
  expect(input.value).not.toContain('特征值')
  await key('z', { ctrlKey: true })
  expect(input.value).toBe('附注：请重点看第 2 题\n\n1. A. 特征值')
  localStorage.removeItem('mx_composer_draft:anon:main:c1')
})

it('isolates unsent drafts per project and preserves original drafts across ephemeral handoff prefills', async () => {
  const renderWithScope = async (projectId: number | null) => {
    await act(async () => {
      root.render(
        <QueryClientProvider client={queryClient}>
          <TooltipProvider>
            <Composer
              ref={composer}
              busy={false}
              streaming={false}
              onSubmit={onSubmit}
              onStop={vi.fn()}
              userId={7}
              conversationId={null}
              projectId={projectId}
            />
          </TooltipProvider>
        </QueryClientProvider>,
      )
    })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
  }

  // 1. User types an unsent draft inside project 123 ("法语发音").
  await renderWithScope(123)
  await type('我的法语笔记还没写完')
  expect(localStorage.getItem('mx_composer_draft:u7:main:new:p123')).toBe('我的法语笔记还没写完')

  // 2. Navigating from roadmap opens unscoped new chat (projectId=null) with ephemeral prefill.
  await renderWithScope(null)
  await act(async () => {
    composer.current?.fill('请带我学习「闭包里的变量」', { preserveDraft: true })
  })
  expect(host.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('请带我学习「闭包里的变量」')
  expect(localStorage.getItem('mx_composer_draft:u7:main:new:p123')).toBe('我的法语笔记还没写完')

  // 3. Returning to project 123 immediately restores the unsent French draft.
  await renderWithScope(123)
  expect(host.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('我的法语笔记还没写完')

  // 4. Same-scope (projectId=null) unsent draft is also preserved and never concatenated on prefill or send.
  await renderWithScope(null)
  await type('我的主聊天未发草稿')
  expect(localStorage.getItem('mx_composer_draft:u7:main:new')).toBe('我的主聊天未发草稿')

  await act(async () => {
    composer.current?.fill('面试题 A01-01', { preserveDraft: true })
  })
  expect(host.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('面试题 A01-01')
  expect(localStorage.getItem('mx_composer_draft:u7:main:new')).toBe('我的主聊天未发草稿')

  // Switching to another prefill replaces cleanly without concatenating old or stashed drafts.
  await act(async () => {
    composer.current?.fill('面试题 R04-01', { preserveDraft: true })
  })
  expect(host.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('面试题 R04-01')

  // Clicking restore puts the original unsent draft back verbatim and shows its preview beforehand.
  expect(host.textContent).toContain('已保留原草稿：「我的主聊天未发草稿」')
  const restoreBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('恢复原草稿'),
  )
  expect(restoreBtn).toBeTruthy()
  await act(async () => { restoreBtn!.click() })
  expect(host.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('我的主聊天未发草稿')

  // Manually sending a prefilled prompt sends ONLY the prefilled prompt, clears the box immediately (no flash),
  // and keeps the original draft safely persisted in localStorage.
  await act(async () => {
    composer.current?.fill('面试题 R04-01', { preserveDraft: true })
  })
  const sendBtn = host.querySelector<HTMLButtonElement>('button[aria-label="发送"]')!
  await act(async () => {
    sendBtn.click()
    await new Promise(resolve => setTimeout(resolve, 25))
  })
  expect(onSubmit).toHaveBeenLastCalledWith(expect.objectContaining({ text: '面试题 R04-01' }))
  expect(host.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('')
  expect(localStorage.getItem('mx_composer_draft:u7:main:new')).toBe('我的主聊天未发草稿')
})

it('keeps the original when a temporary send gets its conversation ID after acceptance', async () => {
  await render(null)
  await type('未提交的原稿')
  await act(async () => composer.current?.fill('请带我学习「生成器」'))
  await key('Enter')
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ text: '请带我学习「生成器」' }))
  // Immediately after send (even before conversationId changes), input clears without flashing the old draft.
  expect(host.querySelector('textarea')!.value).toBe('')
  await render(21, true)
  expect(host.querySelector('textarea')!.value).toBe('')
  await render(null)
  expect(host.querySelector('textarea')!.value).toBe('未提交的原稿')
  await key('Enter')
  await render(22, true)
  await render(null)
  expect(host.querySelector('textarea')!.value).toBe('')
})

it.each(['', '原来的草稿'])('persists a hand-edited prefill across remounts and sends only that edit (original: %s)', async original => {
  await render(null)
  if (original) await type(original)
  await act(async () => composer.current?.fill('来自学习路线'))
  await type('手写推导\n第二行')
  await act(async () => root.render(null))
  await render(null)
  expect(host.querySelector('textarea')!.value).toBe('手写推导\n第二行')
  await key('Enter')
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ text: '手写推导\n第二行' }))
  await render(23, true)
  await render(null)
  expect(host.querySelector('textarea')!.value).toBe(original)
})

it('does not erase a newer edit when an earlier send resolves', async () => {
  let accept!: (ok: boolean) => void
  onSubmit.mockImplementationOnce(() => new Promise(resolve => { accept = resolve }))
  await render(42)
  await type('第一句')
  const send = host.querySelector<HTMLButtonElement>('button[aria-label="发送"]')!
  await act(async () => { send.focus(); send.click() })
  expect(document.activeElement).toBe(host.querySelector('textarea'))
  expect(send.disabled).toBe(true)
  expect(send.getAttribute('aria-busy')).toBe('true')
  await key('Enter')
  expect(onSubmit).toHaveBeenCalledTimes(1)
  await type('发送中的下一句')
  const toggle = host.querySelector<HTMLButtonElement>('button[aria-label="上传图片"]')!
  await act(async () => { toggle.focus() })
  await act(async () => accept(true))
  expect(document.activeElement).toBe(toggle)
  expect(send.disabled).toBe(false)
  await render(43)
  await render(42)
  expect(host.querySelector('textarea')!.value).toBe('发送中的下一句')
})

it('swaps instead of losing hand-edited drafts, avoids empty ghost edits, and supports dismissing stashed banner', async () => {
  await render(null)
  await type('原来的草稿内容')
  await act(async () => composer.current?.fill('请带我学习「导数」'))
  await type('我辛辛苦苦写的数学推导')

  // When user hand-edited text over a stashed draft, banner offers bidirectional swap + dismiss.
  const swapBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('切回原草稿'),
  )
  expect(swapBtn).toBeTruthy()
  await act(async () => { swapBtn!.click() })
  expect(host.querySelector('textarea')!.value).toBe('原来的草稿内容')
  expect(host.textContent).toContain('我辛辛苦苦写的数学推导')

  // Swapping again brings the hand-written proof right back (zero data loss).
  const swapBackBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('切回原草稿'),
  )
  expect(swapBackBtn).toBeTruthy()
  await act(async () => { swapBackBtn!.click() })
  expect(host.querySelector('textarea')!.value).toBe('我辛辛苦苦写的数学推导')

  // Clearing the edited input to empty never persists `[""]` into :edits, so remounting cleanly shows the original.
  await type('')
  expect(localStorage.getItem('mx_composer_draft:anon:main:new:edits')).toBeNull()
  await act(async () => root.render(null))
  await render(null)
  expect(host.querySelector('textarea')!.value).toBe('原来的草稿内容')
  expect(host.textContent).not.toContain('已保留原草稿')

  // Dismissing the stashed draft removes the banner cleanly while keeping current text.
  await act(async () => composer.current?.fill('新的预填'))
  await type('改写后的内容')
  const dismissBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('不再保留'),
  )
  expect(dismissBtn).toBeTruthy()
  await act(async () => { dismissBtn!.click() })
  expect(host.querySelector('textarea')!.value).toBe('改写后的内容')
  expect(host.textContent).not.toContain('已保留原草稿')
  expect(localStorage.getItem('mx_composer_draft:anon:main:new')).toBe('改写后的内容')
  expect(localStorage.getItem('mx_composer_draft:anon:main:new:edits')).toBeNull()
})

it('preserves active composer draft when pulling a queued message back for editing', async () => {
  const onRemoveQueued = vi.fn()
  await act(async () => {
    root.render(
      <QueryClientProvider client={queryClient}>
        <TooltipProvider>
          <Composer
            ref={composer}
            busy={true}
            streaming={true}
            onSubmit={onSubmit}
            onStop={vi.fn()}
            conversationId={55}
            queue={[{ id: 'q1', text: '排队中的问题' }]}
            onRemoveQueued={onRemoveQueued}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    )
  })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
  await type('正在打的下一句草稿')
  const editQueuedBtn = host.querySelector<HTMLButtonElement>('button[aria-label="编辑排队消息：排队中的问题"]')!
  expect(editQueuedBtn).toBeTruthy()
  await act(async () => { editQueuedBtn.click() })
  expect(onRemoveQueued).toHaveBeenCalledWith('q1')
  expect(host.querySelector('textarea')!.value).toBe('排队中的问题')
  expect(host.textContent).toContain('正在打的下一句草稿')
})
