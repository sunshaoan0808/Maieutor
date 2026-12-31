import { createContext, useContext, useEffect } from 'react'
import type { SettingsSection } from '../../app/shell/shellStore'

export interface SectionDirtyRegistration {
  section: SettingsSection
  dirtyCount: number
  saving?: boolean
  error?: string | null
  scopeLabel?: '本机' | '当前账号' | '整站'
  onSave?: () => Promise<void> | void
  onReset?: () => void
}

interface SettingsDirtyContextValue {
  register: (reg: SectionDirtyRegistration | null) => void
}

export const SettingsDirtyContext = createContext<SettingsDirtyContextValue>({
  register: () => {},
})

/** Optional hook for settings sections to surface unsaved changes in the right-pane Sticky Dirty Bar. */
export function useRegisterSectionDirty(reg: SectionDirtyRegistration | null) {
  const { register } = useContext(SettingsDirtyContext)
  useEffect(() => {
    register(reg && reg.dirtyCount > 0 ? reg : null)
    return () => register(null)
  }, [register, reg?.section, reg?.dirtyCount, reg?.saving, reg?.error, reg?.scopeLabel, reg?.onSave, reg?.onReset])
}
