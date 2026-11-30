import { useEffect, type RefObject } from 'react'

const overlays = '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], [data-radix-popper-content-wrapper]'

export function isRecallHotkeyBlocked(event: KeyboardEvent) {
  return event.defaultPrevented || event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || !!document.querySelector(overlays)
}

/** Recall is a page shortcut, never an editor, overlay, or native activation shortcut. */
export function useRecallHotkeys(onKey: (event: KeyboardEvent) => void, root?: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const handle = (event: KeyboardEvent) => {
      if (isRecallHotkeyBlocked(event)) return
      const target = event.target instanceof Element ? event.target : null
      if (root && (!root.current?.contains(document.activeElement) || root.current.closest('[inert], [aria-hidden="true"]'))) return
      if (target?.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [inert], [data-no-recall-hotkeys]')) return
      if ((event.key === 'Enter' || event.key === ' ') && target?.closest('button, a, [role="button"], [role="link"]')) return
      onKey(event)
    }
    window.addEventListener('keydown', handle)
    return () => window.removeEventListener('keydown', handle)
  }, [onKey, root])
}
