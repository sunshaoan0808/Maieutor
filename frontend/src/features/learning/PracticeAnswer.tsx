import { useId } from 'react'
import { tr } from '../../i18n'
import s from '../roadmap/goalOutcome.module.css'

export function PracticeAnswer({ options, label, value, onChange, disabled = false, placeholder }: {
  options?: string[] | null
  label: string
  value: string
  onChange: (answer: string) => void
  disabled?: boolean
  placeholder?: string
}) {
  const name = useId()
  if (options?.length) return (
    <fieldset disabled={disabled} className={s.options}>
      <legend>{tr(label)}</legend>
      {options.map((option, index) => <label key={index} className={s.option}>
        <input type="radio" name={name} value={option} checked={value === option} onChange={() => onChange(option)} />
        <span>{option}</span>
      </label>)}
    </fieldset>
  )
  return <label className={s.field}>
    {tr(label)}
    <textarea value={value} onChange={event => onChange(event.target.value)} disabled={disabled}
      placeholder={placeholder && tr(placeholder)} rows={3} maxLength={10000} />
  </label>
}
