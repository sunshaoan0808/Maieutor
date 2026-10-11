import { useMemo, useState } from 'react'
import { Check, ChevronDown, Search, X } from 'lucide-react'
import { Input, Popover } from '../../ui'
import { filterByName } from './labModel'
import s from './lab.module.css'

/*
 * Searchable concept picker. Confirmed concept lists run into the hundreds,
 * so the kit's plain Select is not enough: the popover filters by name and
 * shows the first matches.
 */

interface ConceptOption {
  id: number
  name: string
}

function OptionList({
  options,
  isSelected,
  onPick,
  label,
}: {
  options: ConceptOption[]
  isSelected: (id: number) => boolean
  onPick: (id: number) => void
  label: string
}) {
  const [query, setQuery] = useState('')
  const shown = useMemo(() => filterByName(options, query), [options, query])
  return (
    <div className={s.picker}>
      <Input size="sm" autoFocus prefix={<Search />} placeholder="搜索概念" aria-label={`${label}：搜索`} value={query} onChange={e => setQuery(e.target.value)} />
      <div className={s.pickerList} role="listbox" aria-label={label}>
        {shown.length === 0 ? (
          <p className={s.pickerEmpty}>{options.length === 0 ? '还没有已确认的概念' : '没有匹配的概念'}</p>
        ) : (
          shown.map(o => {
            const on = isSelected(o.id)
            return (
              <button key={o.id} type="button" role="option" aria-selected={on} className={s.pickerOption} onClick={() => onPick(o.id)}>
                <span>{o.name}</span>
                {on && <Check aria-hidden />}
              </button>
            )
          })
        )}
      </div>
      {shown.length < options.length && !query && <p className={s.pickerMore}>输入名称搜索其余 {options.length - shown.length} 个</p>}
    </div>
  )
}

export function ConceptPicker({
  options,
  value,
  onChange,
  placeholder = '选择概念',
  label,
  disabled,
}: {
  options: ConceptOption[]
  value: number | undefined
  onChange: (id: number | undefined) => void
  placeholder?: string
  label: string
  disabled?: boolean
}) {
  const [open, setOpen] = useState(false)
  const current = options.find(o => o.id === value)
  return (
    <div className={s.pickerWrap}>
      <Popover
        open={open}
        onOpenChange={setOpen}
        width="var(--radix-popover-trigger-width)"
        trigger={
          <button type="button" className={s.pickerTrigger} disabled={disabled} aria-label={label} data-empty={!current || undefined}>
            <span>{current?.name ?? placeholder}</span>
            <ChevronDown aria-hidden />
          </button>
        }
      >
        <OptionList
          options={options}
          label={label}
          isSelected={id => id === value}
          onPick={id => {
            onChange(id)
            setOpen(false)
          }}
        />
      </Popover>
      {current && !disabled && (
        <button type="button" className={s.pickerClear} aria-label={`清除${label}`} onClick={() => onChange(undefined)}>
          <X aria-hidden />
        </button>
      )}
    </div>
  )
}

export function ConceptMultiPicker({
  options,
  value,
  onChange,
  placeholder = '添加概念',
  label,
}: {
  options: ConceptOption[]
  value: number[]
  onChange: (ids: number[]) => void
  placeholder?: string
  label: string
}) {
  const byId = new Map(options.map(o => [o.id, o]))
  const toggle = (id: number) => onChange(value.includes(id) ? value.filter(v => v !== id) : [...value, id])
  return (
    <div className={s.multi}>
      {value.map(id => (
        <span key={id} className={s.token}>
          {byId.get(id)?.name ?? `#${id}`}
          <button type="button" aria-label={`移除 ${byId.get(id)?.name ?? id}`} onClick={() => toggle(id)}>
            <X aria-hidden />
          </button>
        </span>
      ))}
      <Popover
        width="18rem"
        trigger={
          <button type="button" className={s.tokenAdd} aria-label={label}>
            {value.length ? '添加' : placeholder}
            <ChevronDown aria-hidden />
          </button>
        }
      >
        <OptionList options={options} label={label} isSelected={id => value.includes(id)} onPick={toggle} />
      </Popover>
    </div>
  )
}
