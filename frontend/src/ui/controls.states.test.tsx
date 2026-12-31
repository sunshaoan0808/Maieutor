import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Button } from './controls'
import { ActionStrip, ActionTile, GlassCapsule, InlineEditableTitle, SplitAction } from './craft'
import { Input, Textarea } from './forms'
import { Switch } from './forms-extra'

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

describe('craft primitives & tactile Button extensions', () => {
  it('supports Button hero/editorial variants and live accent dot without altering textContent', () => {
    const onHero = vi.fn()
    act(() => root.render(<>
      <Button variant="hero" accent="live" onClick={onHero}>Start</Button>
      <Button variant="editorial" loading onClick={onHero}>Details</Button>
    </>))
    const [hero, editorial] = host.querySelectorAll('button')
    expect(hero.textContent).toBe('Start')
    expect(hero.querySelector('[aria-hidden]')).not.toBeNull()
    act(() => hero.click())
    expect(onHero).toHaveBeenCalledTimes(1)
    act(() => editorial.click())
    expect(onHero).toHaveBeenCalledTimes(1)
  })

  it('fires independent primary and secondary actions on SplitAction and suppresses clicks while loading', () => {
    const primary = vi.fn()
    const secondary = vi.fn()
    act(() => root.render(
      <SplitAction
        label="Run"
        accent="live"
        onClick={primary}
        secondary={{ ariaLabel: 'Inspect', onClick: secondary }}
      />,
    ))
    const [left, right] = host.querySelectorAll('button')
    act(() => left.click())
    act(() => right.click())
    expect(primary).toHaveBeenCalledTimes(1)
    expect(secondary).toHaveBeenCalledTimes(1)

    act(() => root.render(
      <SplitAction label="Run" loading onClick={primary} />,
    ))
    act(() => host.querySelector('button')!.click())
    expect(primary).toHaveBeenCalledTimes(1)
  })

  it('renders GlassCapsule, ActionStrip interactive vs status modes, and ActionTile', () => {
    const onStrip = vi.fn()
    const onTile = vi.fn()
    act(() => root.render(<>
      <GlassCapsule role="toolbar" aria-label="Tools" magnetic>
        <button type="button" data-capsule-item>One</button>
        <button type="button" data-capsule-item>Two</button>
      </GlassCapsule>
      <ActionStrip tone="evidence" title="Queued" detail="2 items" progress={{ percent: 50, label: '50%' }} onClick={onStrip} />
      <ActionStrip tone="live" title="Running" action={<button type="button">Cancel</button>} />
      <ActionTile icon={<span>*</span>} title="Extract" description="Build cards" onClick={onTile} />
    </>))
    expect(host.querySelector('[role="toolbar"]')?.getAttribute('aria-label')).toBe('Tools')
    expect(host.querySelector('[role="progressbar"]')?.getAttribute('aria-valuenow')).toBe('50')
    expect(host.querySelector('[role="status"]')?.textContent).toContain('Running')
    const stripBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('Queued'))!
    act(() => stripBtn.click())
    expect(onStrip).toHaveBeenCalledTimes(1)
    const tileBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('Extract'))!
    act(() => tileBtn.click())
    expect(onTile).toHaveBeenCalledTimes(1)
  })

  it('commits trimmed edits on Enter/blur and reverts on Escape in InlineEditableTitle', () => {
    const onCommit = vi.fn()
    act(() => root.render(
      <InlineEditableTitle value="Original" ariaLabel="Edit title" onCommit={onCommit} />,
    ))
    act(() => host.querySelector('button')!.click())
    const input = host.querySelector<HTMLInputElement>('input')!
    expect(input.value).toBe('Original')
    // Escape cancels without committing
    act(() => {
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    })
    expect(onCommit).not.toHaveBeenCalled()
    expect(host.querySelector('input')).toBeNull()

    // Enter commits trimmed changed title
    act(() => host.querySelector('button')!.click())
    const input2 = host.querySelector<HTMLInputElement>('input')!
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    act(() => {
      setter.call(input2, '  Updated  ')
      input2.dispatchEvent(new Event('input', { bubbles: true }))
    })
    act(() => {
      input2.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    })
    expect(onCommit).toHaveBeenCalledWith('Updated')
  })
})
