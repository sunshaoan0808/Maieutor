import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Button } from './controls'
import { Input, Switch, Textarea } from './forms'

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('Button loading activation contract', () => {
  it('cancels native submit activation, preserves focus/name and resumes when ready', () => {
    const submit = vi.fn((event: React.FormEvent) => event.preventDefault())
    const click = vi.fn()
    const render = (loading: boolean) => act(() => root.render(
      <form onSubmit={submit}>
        <input name="title" />
        <Button type="submit" loading={loading} onClick={click} aria-busy={false}>Save</Button>
      </form>,
    ))
    render(false)
    const button = host.querySelector('button')!
    button.focus()
    act(() => button.click())
    expect(submit).toHaveBeenCalledTimes(1)
    render(true)
    expect(button.disabled).toBe(false)
    expect(document.activeElement).toBe(button)
    expect(button.textContent).toBe('Save')
    expect(button.getAttribute('aria-busy')).toBe('true')
    expect(button.getAttribute('aria-disabled')).toBe('true')
    act(() => {
      button.click()
      button.click()
    })
    // Keyboard activation (Enter/Space) also produces a cancelable click.
    const activation = new MouseEvent('click', { bubbles: true, cancelable: true, detail: 0 })
    act(() => button.dispatchEvent(activation))
    expect(activation.defaultPrevented).toBe(true)
    expect(submit).toHaveBeenCalledTimes(1)
    expect(click).toHaveBeenCalledTimes(1)
    render(false)
    act(() => button.click())
    expect(submit).toHaveBeenCalledTimes(2)
    expect(click).toHaveBeenCalledTimes(2)
    expect(button.hasAttribute('aria-busy')).toBe(true) // caller's false is restored
    expect(button.getAttribute('aria-busy')).toBe('false')
    expect(button.hasAttribute('aria-disabled')).toBe(false)
  })

  it('keeps explicit native disabled even while loading', () => {
    const click = vi.fn()
    act(() => root.render(<Button disabled loading onClick={click}>Save</Button>))
    const button = host.querySelector('button')!
    expect(button.disabled).toBe(true)
    act(() => button.click())
    expect(click).not.toHaveBeenCalled()
    button.focus()
    expect(document.activeElement).not.toBe(button)
  })

  it('blocks a second native activation after a form handler sets loading', () => {
    const submit = vi.fn()
    function Form() {
      const [loading, setLoading] = useState(false)
      return <form onSubmit={event => {
        event.preventDefault()
        submit()
        setLoading(true)
      }}><Button type="submit" loading={loading}>Save</Button></form>
    }
    act(() => root.render(<Form />))
    act(() => host.querySelector('button')!.click())
    act(() => host.querySelector('button')!.click())
    expect(submit).toHaveBeenCalledTimes(1)
  })

  it('does not claim to guard direct form submission; handler must own that boundary', () => {
    const submit = vi.fn((event: React.FormEvent) => event.preventDefault())
    act(() => root.render(<form onSubmit={submit}><Button type="submit" loading>Save</Button></form>))
    act(() => host.querySelector('form')!.requestSubmit())
    expect(submit).toHaveBeenCalledTimes(1)
  })
})

describe('form state semantics', () => {
  it('exposes invalid and disabled states without losing accessible names', () => {
    act(() => root.render(<>
      <Input aria-label="Title" invalid disabled />
      <Textarea aria-label="Details" invalid />
      <Switch ariaLabel="Sync" checked={false} onCheckedChange={() => {}} />
    </>))
    const input = host.querySelector('input')!
    expect(input.disabled).toBe(true)
    expect(input.getAttribute('aria-invalid')).toBe('true')
    expect(input.parentElement!.dataset.invalid).toBe('true')
    expect(input.parentElement!.dataset.disabled).toBe('true')
    expect(host.querySelector('textarea')!.getAttribute('aria-invalid')).toBe('true')
    const toggle = host.querySelector('[role="switch"]')!
    expect(toggle.getAttribute('aria-checked')).toBe('false')
    expect(toggle.getAttribute('aria-label')).toBe('Sync')
  })
})
