// AppShell accepts either modifier; show the one used by the current platform.
export const modKey = typeof navigator !== 'undefined' && /Mac|iPhone|iPad|iPod/.test(navigator.platform) ? '⌘' : 'Ctrl'
