import { useEffect, useState, FormEvent, ChangeEvent } from 'react'
import { Plus, Edit2, Save, X, Loader2, AlertCircle } from 'lucide-react'
import {
  listProfiles,
  createProfile,
  updateProfile,
  activateProfile,
  type LearnerProfile,
  type ProfilesState,
  GENDER_OPTIONS,
  LANGUAGE_OPTIONS,
} from '../../services/profilesApi'
import styles from './ProfileSwitcher.module.css'

export default function ProfileSwitcher({ onChanged }: { onChanged?: () => void }) {
  const [state, setState] = useState<ProfilesState | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [creating, setCreating] = useState(false)
  const [formValues, setFormValues] = useState<{
    name: string
    gender: LearnerProfile['gender']
    teaching_language: LearnerProfile['teaching_language']
  }>({ name: '', gender: 'unspecified', teaching_language: 'zh-CN' })
  const [formError, setFormError] = useState<string | null>(null)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await listProfiles()
      setState(data)
    } catch (err) {
      setError('学习档案加载失败，请重试')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  if (loading) {
    return (
      <div className={styles.wrapper} role="status" aria-live="polite">
        <span className={styles.loading}>
          <Loader2 className={styles.spinner} size={14} aria-hidden="true" />
          正在读取学习档案…
        </span>
      </div>
    )
  }

  if (!state) {
    return (
      <div className={styles.wrapper} role="alert">
        <span>{error || '无法读取学习档案'}</span>
        <button
          type="button"
          className={styles.retryButton}
          onClick={load}
        >
          <Loader2 size={14} aria-hidden="true" />
          重试
        </button>
      </div>
    )
  }

  const { profiles, active_profile_id, max_profiles } = state
  const activeProfile = profiles.find((p) => p.id === active_profile_id)
  const activeIndex = activeProfile ? profiles.findIndex((p) => p.id === active_profile_id) : -1

  const handleActivate = async (profileId: number) => {
    if (profileId === active_profile_id) return
    setBusy(`activate:${profileId}`)
    setError(null)
    try {
      const newState = await activateProfile(profileId)
      setState(newState)
      onChanged?.()
    } catch (err) {
      setError('切换档案失败，请稍后再试')
    } finally {
      setBusy(null)
    }
  }

  const startCreate = () => {
    if (profiles.length >= max_profiles) return
    setFormValues({ name: '', gender: 'unspecified', teaching_language: 'zh-CN' })
    setFormError(null)
    setCreating(true)
  }

  const startEdit = (profile: LearnerProfile) => {
    setEditingId(profile.id)
    setFormValues({
      name: profile.name,
      gender: profile.gender,
      teaching_language: profile.teaching_language,
    })
    setFormError(null)
  }

  const cancelForm = () => {
    setCreating(false)
    setEditingId(null)
    setFormError(null)
  }

  const handleFormSubmit = async (event: FormEvent) => {
    event.preventDefault()
    const trimmed = formValues.name.trim()
    if (!trimmed) {
      setFormError('档案名称不能为空')
      return
    }
    const isCreate = creating
    const key = isCreate ? 'create' : `edit:${editingId}`
    setBusy(key)
    setFormError(null)
    try {
      let newState: ProfilesState
      if (isCreate) {
        newState = await createProfile({
          name: trimmed,
          gender: formValues.gender,
          teaching_language: formValues.teaching_language,
        })
      } else if (editingId != null) {
        newState = await updateProfile(editingId, {
          name: trimmed,
          gender: formValues.gender,
          teaching_language: formValues.teaching_language,
        })
      } else {
        return
      }
      setState(newState)
      cancelForm()
      onChanged?.()
    } catch (err) {
      setFormError('保存失败，请稍后再试')
    } finally {
      setBusy(null)
    }
  }

  const handleChange = (
    event: ChangeEvent<HTMLInputElement | HTMLSelectElement>
  ) => {
    const { name, value } = event.target
    setFormValues((prev) => ({ ...prev, [name]: value }))
  }

  const isFull = profiles.length >= max_profiles

  return (
    <div className={styles.wrapper}>
      <div className={styles.headerRow}>
        <span className={styles.summary}>
          学习档案 {activeIndex + 1}/{max_profiles}（{activeProfile?.name || '—'}）
        </span>
        <div className={styles.chipRow}>
          {profiles.map((profile) => (
            <button
              key={profile.id}
              type="button"
              className={`${styles.chip} ${profile.is_active ? styles.chipActive : ''}`}
              onClick={() => handleActivate(profile.id)}
              disabled={profile.is_active || busy?.startsWith('activate:')}
              aria-current={profile.is_active ? 'true' : 'false'}
              aria-label={profile.name}
            >
              {profile.name}
              {busy === `activate:${profile.id}` && (
                <Loader2 className={styles.spinner} size={12} aria-hidden="true" />
              )}
            </button>
          ))}
        </div>
      </div>

      {(error || formError) && (
        <div className={styles.noticeError} role="alert">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{error || formError}</span>
        </div>
      )}

      {!creating && editingId === null && (
        <div className={styles.actionRow}>
          <button
            type="button"
            className={styles.primaryButton}
            onClick={startCreate}
            disabled={isFull || Boolean(busy)}
            aria-disabled={isFull}
          >
            {isFull ? (
              <>
                <AlertCircle size={14} aria-hidden="true" />
                已满 5 个
              </>
            ) : (
              <>
                <Plus size={14} aria-hidden="true" />
                新档案
              </>
            )}
          </button>
          {activeProfile && (
            <button
              type="button"
              className={styles.secondaryButton}
              onClick={() => startEdit(activeProfile)}
              disabled={Boolean(busy)}
            >
              <Edit2 size={14} aria-hidden="true" />
              编辑当前档案
            </button>
          )}
        </div>
      )}

      {(creating || editingId != null) && (
        <form className={styles.formPanel} onSubmit={handleFormSubmit}>
          <div className={styles.field}>
            <label htmlFor="profile-name" className={styles.label}>
              昵称
            </label>
            <input
              id="profile-name"
              name="name"
              type="text"
              className={styles.input}
              value={formValues.name}
              onChange={handleChange}
              maxLength={30}
              autoFocus
              disabled={Boolean(busy)}
              placeholder="最多 30 字"
            />
          </div>

          <div className={styles.field}>
            <label htmlFor="profile-gender" className={styles.label}>
              性别
            </label>
            <select
              id="profile-gender"
              name="gender"
              className={styles.select}
              value={formValues.gender}
              onChange={handleChange}
              disabled={Boolean(busy)}
            >
              {GENDER_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div className={styles.field}>
            <label htmlFor="profile-language" className={styles.label}>
              教学语言
            </label>
            <select
              id="profile-language"
              name="teaching_language"
              className={styles.select}
              value={formValues.teaching_language}
              onChange={handleChange}
              disabled={Boolean(busy)}
            >
              {LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          {formError && (
            <div className={styles.formError} role="alert">
              <AlertCircle size={12} aria-hidden="true" />
              <span>{formError}</span>
            </div>
          )}

          <div className={styles.formActions}>
            <button
              type="submit"
              className={styles.saveButton}
              disabled={Boolean(busy)}
            >
              {busy ? (
                <Loader2 className={styles.spinner} size={14} aria-hidden="true" />
              ) : (
                <>
                  <Save size={14} aria-hidden="true" />
                  保存
                </>
              )}
            </button>
            <button
              type="button"
              className={styles.cancelButton}
              onClick={cancelForm}
              disabled={Boolean(busy)}
            >
              <X size={14} aria-hidden="true" />
              取消
            </button>
          </div>
        </form>
      )}
    </div>
  )
}
