import { useEffect, useRef, useState } from 'react'
import { Badge, Button, Checkbox, Chip, Dialog, Field, Input, Notice, Skeleton, Tabs, Textarea, toast } from '../../ui'
import { tr, trf } from '../../i18n'
import { checkPersonaCard, previewPersonaCard, savePersonaCard, type PersonaCheck, type PersonaPreview } from '../../services/coachApi'
import s from './personaImport.module.css'

const reasons = {
  distress: '卖惨', emotional_pressure: '情感要挟',
  human_impersonation: '冒充真人', policy_override: '修改教学规则',
}
export function PersonaCheckReport({ check }: { check: Pick<PersonaCheck, 'removed' | 'retained_sentences'> }) {
  return <div className={s.report}>
    <p>{trf('保留了 {0} 句设定', [check.retained_sentences])}</p>
    {check.removed.length > 0 && <>
      <p>{trf('已移除 {0} 句', [check.removed.length])}</p>
      <ul className={s.removed}>{check.removed.map((item, index) =>
        <li key={index}><del>{item.text}</del><Chip>{tr(reasons[item.reason])}</Chip></li>)}</ul>
    </>}
    <Notice>{tr('人格只改变说话方式。教练仍会如实说明自己是 AI，也不会直接替你写答案。')}</Notice>
  </div>
}

export function PersonaImportDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [step, setStep] = useState(1)
  const [tab, setTab] = useState<'paste' | 'upload'>('paste')
  const [text, setText] = useState('')
  const [name, setName] = useState('')
  const [check, setCheck] = useState<PersonaCheck | null>(null)
  const [preview, setPreview] = useState<PersonaPreview | null>(null)
  const [useAi, setUseAi] = useState(true)
  const [busy, setBusy] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [slow, setSlow] = useState(false)
  const [error, setError] = useState('')
  const [attempts, setAttempts] = useState(0)
  const request = useRef<AbortController | null>(null)
  const generation = useRef(0)
  const mounted = useRef(true)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; request.current?.abort() } }, [])
  const count = Array.from(text).length

  const updateText = (value: string) => {
    setText(value)
    setError('')
    if (!name.trim()) {
      try {
        const card = JSON.parse(value)
        const candidate = card.spec === 'chara_card_v2' ? card.data?.name : card.name
        if (typeof candidate === 'string') setName(candidate.slice(0, 100))
      } catch { /* Plain text is also supported. */ }
    }
  }
  const upload = async (file?: File) => {
    if (!file) return
    if (!/\.(txt|md|json)$/i.test(file.name)) {
      setError(tr('暂不支持图片格式的角色卡，请复制其中的文字'))
      return
    }
    if (file.size > 64 * 1024) { setError(tr('文件不能超过 64 KB')); return }
    try { updateText(await file.text()) } catch { setError(tr('没能读取文件，请重试。')) }
  }
  const inspect = async () => {
    if (busy || count > 4000 || !text.trim() || !name.trim()) return
    setBusy(true); setError('')
    try {
      const result = await checkPersonaCard(name, text)
      if (mounted.current) { setCheck(result); setStep(2) }
    } catch { if (mounted.current) setError(tr('检查失败，请确认 JSON 格式并重试。')) }
    finally { if (mounted.current) setBusy(false) }
  }
  const skip = () => {
    generation.current += 1
    request.current?.abort()
    setGenerating(false); setSlow(false)
    setPreview({ status: 'skipped', first_mes: check?.first_mes ?? '', examples: null, preview_token: null })
  }
  const generate = async () => {
    const current = ++generation.current
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setStep(3); setError(''); setGenerating(true); setSlow(false); setPreview(null)
    setAttempts(value => value + 1)
    const timer = window.setTimeout(() => { if (mounted.current && generation.current === current) setSlow(true) }, 20_000)
    try {
      const result = await previewPersonaCard(name, text, useAi, controller.signal)
      if (mounted.current && generation.current === current) setPreview(result)
    } catch {
      if (mounted.current && generation.current === current) {
        setPreview({ status: 'skipped', first_mes: check?.first_mes ?? '', examples: null, preview_token: null })
        setError(tr('预览暂不可用，可以跳过并保存。'))
      }
    } finally {
      window.clearTimeout(timer)
      if (mounted.current && generation.current === current) { setGenerating(false); setSlow(false) }
    }
  }
  const back = () => { skip(); setStep(1); setAttempts(0); setError('') }
  const save = async (activate: boolean) => {
    if (busy || generating) return
    setBusy(true); setError('')
    try {
      const saved = await savePersonaCard(name, text, activate, preview?.preview_token ?? null)
      if (!mounted.current) return
      toast.success(activate ? trf('已启用「{0}」', [saved.name]) : tr('人格已保存'))
      onSaved(); onClose()
    } catch { if (mounted.current) setError(tr('保存失败，请重试或重新检查。')) }
    finally { if (mounted.current) setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}
    title={step === 1 ? tr('导入人格卡') : step === 2 ? tr('检查结果') : tr('预览人格')}
    description={tr('1 粘贴 · 2 检查 · 3 预览')} width={40} className={s.dialog}
    footer={<>
      {step === 1 ? <>
        <Button variant="ghost" onClick={onClose}>{tr('取消')}</Button>
        <Button disabled={busy || !name.trim() || !text.trim() || count > 4000} onClick={() => void inspect()}>{tr('下一步：检查')}</Button>
      </> : step === 2 ? <>
        <Button variant="ghost" onClick={back}>{tr('返回修改')}</Button>
        <Button disabled={!check?.valid} onClick={() => void generate()}>{tr('下一步：预览')}</Button>
      </> : <>
        <Button variant="ghost" disabled={busy} onClick={back}>{tr('返回修改')}</Button>
        <Button variant="secondary" disabled={busy || generating} onClick={() => void save(false)}>{tr('保存但先不用')}</Button>
        <Button disabled={busy || generating} onClick={() => void save(true)}>{tr('启用这个人格')}</Button>
      </>}
    </>}>
    <div className={s.content} aria-busy={busy}>
      {error && <Notice tone="danger">{error}</Notice>}
      {step === 1 && <>
        <p>{tr('把人设、提示词或角色卡放进来。它只会改变教练说话的方式。')}</p>
        <Tabs value={tab} onValueChange={setTab} ariaLabel={tr('导入方式')}
          items={[{ value: 'paste', label: tr('粘贴文本') }, { value: 'upload', label: tr('上传文件') }]} />
        {tab === 'upload' && <Field label={tr('选择文件')} hint={tr('支持 TXT、Markdown、JSON；单个文件最多 64 KB。')}>
          <input aria-label={tr('选择文件')} type="file" accept=".txt,.md,.json" onChange={e => void upload(e.target.files?.[0])} />
        </Field>}
        <Field label={tr('人格卡文本')} htmlFor="persona-text">
          <Textarea id="persona-text" value={text} rows={9} onChange={e => updateText(e.target.value)} />
        </Field>
        <span className={s.count} data-invalid={count > 4000}>{count} / 4000</span>
        {count > 4000 && <Notice tone="danger">{tr('太长了，最多 4000 字。可以删掉世界观或示例对话。')}</Notice>}
        <Field label={tr('名称')} htmlFor="persona-name">
          <Input id="persona-name" value={name} maxLength={100} onChange={e => setName(e.target.value)} />
        </Field>
      </>}
      {step === 2 && check && <>
        <PersonaCheckReport check={check} />
        {!check.valid && <Notice tone="danger">{tr('去掉不合适的内容后，这张卡几乎没有剩下可用的设定。')}</Notice>}
        <Checkbox checked={useAi} onCheckedChange={setUseAi} label={tr('使用当前模型生成预览（会消耗模型额度）')} />
      </>}
      {step === 3 && <>
        {generating ? <>
          <Skeleton height={120} />
          <p>{slow ? tr('模型响应较慢') : tr('正在生成预览…')}</p>
          <Button variant="ghost" onClick={skip}>{tr('跳过预览')}</Button>
        </> : <>
          {preview?.status !== 'ready' && <Notice>{preview?.status === 'rejected'
            ? tr('这次生成的示例不合适，已丢弃') : tr('未使用模型预览，仍然可以保存并启用。')}</Notice>}
          <div className={s.previews}>
            {(preview?.examples ? [['greeting', tr('打招呼')], ['review', tr('提醒复习')]] : [['greeting', tr('打招呼')]]).map(([key, label]) =>
              <section key={key} className={s.preview}><h3>{label}</h3><p><Badge>AI</Badge> {check?.name}</p>
                <p>{preview?.examples?.[key as 'greeting' | 'review'] || (key === 'greeting' ? preview?.first_mes : '') || tr('这张卡没有招呼语，可以直接启用。')}</p>
              </section>)}
          </div>
          {useAi && <Button variant="ghost" disabled={busy || attempts >= 4} onClick={() => void generate()}>
            {trf('换一组（还可以换 {0} 次）', [Math.max(0, 4 - attempts)])}
          </Button>}
        </>}
      </>}
    </div>
  </Dialog>
}
