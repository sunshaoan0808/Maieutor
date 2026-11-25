import { useState } from 'react'
import { ListFilter, Play, Plus, RefreshCw } from 'lucide-react'
import { tr } from '../../../i18n'
import { Button, Checkbox, IconButton, Input } from '../../../ui'
import s from './modelConnection.module.css'

interface ModelCatalogProps {
  catalog: string[] | null
  selected: string[]
  onChange: (models: string[]) => void
  onFetch: () => void
  onTest: (model: string) => void
  canConnect: boolean
  busy: boolean
  fetching: boolean
  testing: string | null
}

export function ModelCatalog({ catalog, selected, onChange, onFetch, onTest, canConnect, busy, fetching, testing }: ModelCatalogProps) {
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(40)
  const term = query.trim()
  const options = [...new Set([...(catalog ?? []), ...selected])]
  const visible = options.filter(id => id.toLowerCase().includes(term.toLowerCase()))
  const chosen = new Set(selected)
  const checkedCount = visible.filter(id => chosen.has(id)).length
  const canAdd = Boolean(term) && !/\s/.test(term) && !options.includes(term)
  function toggle(id: string, checked: boolean) {
    onChange(checked ? [...new Set([...selected, id])] : selected.filter(item => item !== id))
  }
  function addTyped() {
    if (!canAdd) return
    toggle(term, true)
    setQuery('')
    setLimit(40)
  }

  return (
    <section className={s.catalog} aria-labelledby="ai-catalog-title">
      <div className={s.heading}>
        <div className={s.titleLine}>
          <h3 id="ai-catalog-title">可用模型</h3>
          {selected.length > 0 && <span className={s.subtle}>{`已选 ${selected.length} 个`}</span>}
        </div>
        <Button size="sm" icon={<RefreshCw />} loading={fetching} disabled={busy || !canConnect} onClick={onFetch}>获取模型</Button>
      </div>
      <div className={s.searchLine}>
        <Input id="ai-model-filter" aria-label="搜索或输入模型 ID" placeholder="搜索或输入模型 ID" prefix={<ListFilter />}
          autoComplete="off" spellCheck={false} value={query} disabled={busy}
          onChange={e => { setQuery(e.target.value); setLimit(40) }}
          onKeyDown={e => { if (e.key === 'Enter' && !visible.length && !e.nativeEvent.isComposing) { e.preventDefault(); addTyped() } }} />
        {canAdd && <Button size="sm" icon={<Plus />} disabled={busy} onClick={addTyped}>添加此 ID</Button>}
      </div>
      {visible.length > 0 ? (
        <div className={s.modelList}>
          {catalog != null && visible.length > 1 && (
            <div className={s.bulk}>
              <Checkbox label={term ? '选择筛选结果' : '全选'} disabled={busy}
                checked={checkedCount === visible.length} indeterminate={checkedCount > 0 && checkedCount < visible.length}
                onCheckedChange={checked => {
                  const matches = new Set(visible)
                  onChange(checked ? [...new Set([...selected, ...visible])] : selected.filter(id => !matches.has(id)))
                }} />
            </div>
          )}
          <ul className={s.modelItems} aria-label="模型列表">
            {visible.slice(0, limit).map(id => (
              <li key={id} className={s.modelRow}>
                <Checkbox checked={chosen.has(id)} disabled={busy} onCheckedChange={checked => toggle(id, checked)}
                  label={<span className={s.modelId} title={id}>{id}</span>} />
                <IconButton size="sm" label={`测试 ${id}`} disabled={busy || !canConnect} onClick={() => onTest(id)}>
                  {testing === id ? <RefreshCw className={s.spin} /> : <Play />}
                </IconButton>
              </li>
            ))}
            {visible.length > limit && <li className={s.more}><Button size="sm" variant="ghost" onClick={() => setLimit(limit + 40)}>显示更多</Button></li>}
          </ul>
        </div>
      ) : (
        <p className={s.empty}>
          {term ? '没有匹配的模型，可以添加完整的模型 ID。' : catalog == null
            ? tr('获取服务商的模型列表，或直接输入模型 ID。') : tr('服务商未返回模型，请输入模型 ID 手动添加。')}
        </p>
      )}
    </section>
  )
}
