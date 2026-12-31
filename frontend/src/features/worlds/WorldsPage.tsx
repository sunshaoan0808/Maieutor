import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, Check, Loader2, Plus, RefreshCw, Save, Sparkles } from 'lucide-react'
import { getApiErrorMessage, withAuthQuery } from '../../services/apiClient'
import {
  activateWorld,
  createWorld,
  listWorlds,
  updateCompanion,
  type CompanionSlot,
  type World,
  type WorldCompanion,
} from '../../services/worldsApi'
import { uploadImageStrict } from '../../services/imageApi'
import ProfileSwitcher from '../profiles/ProfileSwitcher'
import styles from './WorldsPage.module.css'

const SLOT_ORDER: CompanionSlot[] = ['npc_a', 'npc_b', 'npc_c']

const SLOT_LABEL: Record<CompanionSlot, string> = {
  npc_a: '同伴一',
  npc_b: '同伴二',
  npc_c: '同伴三',
}

interface CompanionDraft {
  name: string
  bio: string
  pronoun: string
  personality: string
}

type DraftField = keyof CompanionDraft

const EMPTY_COMPANION: CompanionDraft = {
  name: '',
  bio: '',
  pronoun: '',
  personality: '',
}

const draftKey = (worldId: number, slot: CompanionSlot) => `${worldId}:${slot}`

function applyCompanionUpdate(
  worlds: World[],
  worldId: number,
  slot: CompanionSlot,
  updated: WorldCompanion,
): World[] {
  return worlds.map(world => (
    world.id === worldId
      ? {
          ...world,
          companions: (world.companions ?? []).map(companion => (
            companion.slot === slot ? updated : companion
          )),
        }
      : world
  ))
}

function toDraft(companion: WorldCompanion | undefined): CompanionDraft {
  if (!companion) return { ...EMPTY_COMPANION }
  return {
    name: companion.name ?? '',
    bio: companion.bio ?? '',
    pronoun: companion.pronoun ?? '',
    personality: companion.personality ?? '',
  }
}

function getInitial(companion: WorldCompanion | undefined, slotLabel: string): string {
  const name = companion?.name?.trim()
  if (name) return Array.from(name)[0]
  return Array.from(slotLabel)[0]
}

export default function WorldsPage({ onOpenNuwa }: { onOpenNuwa?: (worldId: number) => void }) {
  const [worlds, setWorlds] = useState<World[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [busy, setBusy] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [newName, setNewName] = useState('')
  const [edits, setEdits] = useState<Record<string, CompanionDraft>>({})
  const [savedKey, setSavedKey] = useState<string | null>(null)
  const [avatarFailed, setAvatarFailed] = useState<Record<string, string>>({})
  const avatarInputs = useRef<Record<string, HTMLInputElement | null>>({})

  useEffect(() => {
    let alive = true
    setLoading(true)
    setLoadError(null)
    listWorlds()
      .then(data => {
        if (!alive) return
        const list = Array.isArray(data?.worlds) ? data.worlds : []
        const active = data?.active_world_id
          ?? list.find(world => world.is_active)?.id
          ?? list[0]?.id
          ?? null
        setWorlds(list)
        setActiveId(active)
        setSelectedId(active)
        setEdits({})
        setSavedKey(null)
        setLoading(false)
      })
      .catch(error => {
        if (!alive) return
        setLoadError(getApiErrorMessage(error, '世界设定没能加载出来'))
        setLoading(false)
      })
    return () => { alive = false }
  }, [reloadToken])

  const currentWorld = useMemo(
    () => worlds.find(world => world.id === activeId) ?? worlds.find(world => world.is_active) ?? worlds[0] ?? null,
    [worlds, activeId],
  )

  const selectedWorld = useMemo(
    () => worlds.find(world => world.id === selectedId) ?? currentWorld,
    [worlds, selectedId, currentWorld],
  )

  const selectedCompanions = useMemo(() => {
    const map = new Map<CompanionSlot, WorldCompanion>()
    for (const companion of selectedWorld?.companions ?? []) {
      map.set(companion.slot, companion)
    }
    return map
  }, [selectedWorld])

  const handleActivate = async (worldId: number) => {
    const key = `activate:${worldId}`
    setBusy(key)
    setFormError(null)
    try {
      const updated = await activateWorld(worldId)
      setWorlds(prev => prev.map(world => (
        world.id === worldId
          ? { ...world, ...updated, is_active: true }
          : { ...world, is_active: false }
      )))
      setActiveId(worldId)
      setSelectedId(worldId)
    } catch (error) {
      setFormError(getApiErrorMessage(error, '切换世界失败，请稍后再试'))
    } finally {
      setBusy(null)
    }
  }

  const handleCreate = async () => {
    const name = newName.trim()
    if (!name) return
    setBusy('create')
    setFormError(null)
    try {
      const created = await createWorld(name)
      const nextWorld: World = {
        ...created,
        companions: Array.isArray(created.companions) ? created.companions : [],
      }
      setWorlds(prev => [...prev, nextWorld])
      setNewName('')
      setSelectedId(nextWorld.id)
      if (nextWorld.is_active || !activeId) {
        setActiveId(nextWorld.id)
      }
    } catch (error) {
      setFormError(getApiErrorMessage(error, '新建世界失败，请稍后再试'))
    } finally {
      setBusy(null)
    }
  }

  const handleDraftChange = (
    worldId: number,
    slot: CompanionSlot,
    field: DraftField,
    value: string,
  ) => {
    const key = draftKey(worldId, slot)
    const companion = worlds
      .find(world => world.id === worldId)
      ?.companions?.find(item => item.slot === slot)
    const base = toDraft(companion)
    setEdits(prev => ({
      ...prev,
      [key]: { ...(prev[key] ?? base), [field]: value },
    }))
    setSavedKey(null)
  }

  const handleSaveCompanion = async (
    worldId: number,
    slot: CompanionSlot,
    base: CompanionDraft,
  ) => {
    const key = draftKey(worldId, slot)
    const payload = edits[key] ?? base
    setBusy(`save:${key}`)
    setFormError(null)
    setSavedKey(null)
    try {
      const updated = await updateCompanion(worldId, slot, payload)
      setWorlds(prev => applyCompanionUpdate(prev, worldId, slot, updated))
      setEdits(prev => {
        const next = { ...prev }
        delete next[key]
        return next
      })
      setSavedKey(key)
    } catch (error) {
      setFormError(getApiErrorMessage(error, '同伴设定保存失败，请稍后再试'))
    } finally {
      setBusy(null)
    }
  }

  const handleUploadAvatar = async (
    worldId: number,
    slot: CompanionSlot,
    input: HTMLInputElement,
  ) => {
    const key = draftKey(worldId, slot)
    const file = input.files?.[0]
    if (!file) return
    setBusy(`avatar-up:${key}`)
    setFormError(null)
    try {
      const uploaded = await uploadImageStrict(file)
      const updated = await updateCompanion(worldId, slot, { avatar_url: uploaded.raw_url })
      setWorlds(prev => applyCompanionUpdate(prev, worldId, slot, updated))
      setAvatarFailed(prev => {
        const next = { ...prev }
        delete next[key]
        return next
      })
    } catch (error) {
      setFormError(getApiErrorMessage(error, '头像上传失败，请稍后再试'))
    } finally {
      setBusy(null)
      input.value = ''
    }
  }

  const handleRemoveAvatar = async (worldId: number, slot: CompanionSlot) => {
    const key = draftKey(worldId, slot)
    setBusy(`avatar-rm:${key}`)
    setFormError(null)
    try {
      const updated = await updateCompanion(worldId, slot, { avatar_url: '' })
      setWorlds(prev => applyCompanionUpdate(prev, worldId, slot, updated))
    } catch (error) {
      setFormError(getApiErrorMessage(error, '头像移除失败，请稍后再试'))
    } finally {
      setBusy(null)
    }
  }

  const nuwaEntryDisabled = !selectedWorld || loading || Boolean(loadError)

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <div className={styles.pageHeading}>
          <span className={styles.eyebrow}>WORLDS</span>
          <h1 className={styles.pageTitle}>世界</h1>
        </div>
        <button
          type="button"
          className={styles.nuwaEntry}
          onClick={() => {
            if (selectedWorld) onOpenNuwa?.(selectedWorld.id)
          }}
          disabled={nuwaEntryDisabled}
          aria-label="与女娲对话"
        >
          <Sparkles size={16} aria-hidden="true" />
          <span>与<em className={styles.serifItalic}>女娲</em>对话</span>
          <ArrowRight size={14} aria-hidden="true" />
        </button>
      </header>

      <ProfileSwitcher onChanged={() => setReloadToken(t => t + 1)} />

      {formError ? (
        <div className={styles.noticeError} role="alert">
          <span>{formError}</span>
        </div>
      ) : null}

      {loading ? (
        <p className={styles.loadingState} role="status">
          <span className={styles.loadingRow}>
            <Loader2 className={styles.spinner} size={16} aria-hidden="true" />
            正在翻开世界设定…
          </span>
        </p>
      ) : loadError ? (
        <div className={styles.noticeError} role="alert">
          <span>{loadError}</span>
          <button
            type="button"
            className={styles.inlineRetry}
            onClick={() => setReloadToken(token => token + 1)}
          >
            <RefreshCw size={14} aria-hidden="true" />
            重试
          </button>
        </div>
      ) : null}

      {!loading && !loadError ? (
        <>
          {currentWorld ? (
            <section className={styles.hero} aria-label="当前世界">
              <div className={styles.heroTop}>
                <span className={styles.kicker}>CURRENT WORLD</span>
                {currentWorld.is_active ? (
                  <span className={styles.heroBadge}>
                    <Check size={13} aria-hidden="true" />
                    使用中
                  </span>
                ) : (
                  <span className={`${styles.heroBadge} ${styles.heroBadgeIdle}`}>待激活</span>
                )}
              </div>
              <h2 className={styles.heroName}>{currentWorld.name}</h2>
              {currentWorld.story ? (
                <p className={styles.heroStory}>{currentWorld.story}</p>
              ) : null}
              <ul className={styles.heroCompanions} aria-label="三位同伴">
                {SLOT_ORDER.map(slot => {
                  const companion = (currentWorld.companions ?? [])
                    .find(item => item.slot === slot)
                  return (
                    <li key={slot} className={styles.heroCompanion}>
                      <span className={styles.heroCompanionSlot}>{SLOT_LABEL[slot]}</span>
                      <span className={styles.heroCompanionName}>
                        {companion?.name?.trim() || '未命名'}
                      </span>
                    </li>
                  )
                })}
              </ul>
              <div className={styles.heroActions}>
                <button
                  type="button"
                  className={styles.primaryButton}
                  onClick={() => void handleActivate(currentWorld.id)}
                  disabled={
                    currentWorld.is_active
                    || busy === `activate:${currentWorld.id}`
                  }
                >
                  {busy === `activate:${currentWorld.id}`
                    ? <Loader2 className={styles.spinner} size={15} aria-hidden="true" />
                    : <Check size={15} aria-hidden="true" />}
                  {currentWorld.is_active ? '已激活' : '激活世界'}
                </button>
              </div>
            </section>
          ) : (
            <p className={styles.emptyState}>
              还没有世界。在下方给它起个名字，建立第一个世界吧。
            </p>
          )}

          <section className={styles.section} aria-label="世界列表">
            <div className={styles.sectionHead}>
              <h2 className={styles.sectionTitle}>世界列表</h2>
              <span className={styles.sectionHint}>点选即可编辑该世界，切换后它成为当前世界</span>
            </div>
            <form
              className={styles.createRow}
              onSubmit={event => {
                event.preventDefault()
                void handleCreate()
              }}
            >
              <input
                className={styles.input}
                aria-label="新世界的名字"
                placeholder="新世界的名字"
                value={newName}
                onChange={event => setNewName(event.target.value)}
                maxLength={80}
              />
              <button
                type="submit"
                className={styles.primaryButton}
                disabled={busy === 'create' || !newName.trim()}
              >
                {busy === 'create'
                  ? <Loader2 className={styles.spinner} size={15} aria-hidden="true" />
                  : <Plus size={15} aria-hidden="true" />}
                新建世界
              </button>
            </form>
            {worlds.length === 0 ? (
              <p className={styles.emptyState}>还没有世界，新建一个后就能编辑同伴了。</p>
            ) : (
              <ul className={styles.worldList}>
                {worlds.map(world => {
                  const selected = selectedWorld?.id === world.id
                  const activating = busy === `activate:${world.id}`
                  return (
                    <li
                      key={world.id}
                      className={selected ? `${styles.worldRow} ${styles.worldRowSelected}` : styles.worldRow}
                    >
                      <button
                        type="button"
                        className={styles.pickButton}
                        aria-pressed={selected}
                        onClick={() => setSelectedId(world.id)}
                      >
                        <span className={styles.worldRowName}>{world.name}</span>
                        <span className={styles.worldRowMeta}>
                          {world.is_active ? '当前世界' : `${world.companions?.length ?? 0} 位同伴`}
                        </span>
                      </button>
                      <button
                        type="button"
                        className={`${world.is_active ? styles.ghostButton : styles.secondaryButton} ${styles.worldRowAction}`}
                        onClick={() => void handleActivate(world.id)}
                        disabled={world.is_active || activating}
                      >
                        {activating ? '切换中…' : world.is_active ? '使用中' : '切换'}
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </section>

          <section className={styles.section} aria-label="同伴设定">
            <div className={styles.sectionHead}>
              <h2 className={styles.sectionTitle}>同伴设定</h2>
              <span className={styles.sectionHint}>
                {selectedWorld ? `正在编辑「${selectedWorld.name}」` : '先新建一个世界'}
              </span>
            </div>
            {selectedWorld ? (
              <div className={styles.companionGrid}>
                {SLOT_ORDER.map(slot => {
                  const companion = selectedCompanions.get(slot)
                  const base = toDraft(companion)
                  const key = draftKey(selectedWorld.id, slot)
                  const draft = edits[key] ?? base
                  const saving = busy === `save:${key}`
                  const avatarUrl = companion?.avatar_url?.trim() || ''
                  const avatarBroken = avatarFailed[key] === avatarUrl
                  const showAvatarImg = Boolean(avatarUrl) && !avatarBroken
                  const companionName = companion?.name?.trim() || SLOT_LABEL[slot]
                  const initial = getInitial(companion, SLOT_LABEL[slot])
                  const avatarPending = busy === `avatar-up:${key}` || busy === `avatar-rm:${key}`
                  return (
                    <article
                      key={slot}
                      className={styles.companionCard}
                      data-slot={slot}
                    >
                      <header className={styles.companionHead}>
                        <span className={styles.companionAvatar} aria-hidden="true" data-avatar-type={showAvatarImg ? 'img' : 'initial'}>
                          {showAvatarImg ? (
                            <img
                              className={styles.companionAvatarImg}
                              src={withAuthQuery(avatarUrl)}
                              alt={`${companionName}头像`}
                              data-avatar="img"
                              onError={() =>
                                setAvatarFailed(prev => ({ ...prev, [key]: avatarUrl }))
                              }
                            />
                          ) : (
                            <span className={styles.companionAvatarInitial} data-avatar="initial">{initial}</span>
                          )}
                        </span>
                        <span className={styles.slotBadge}>{SLOT_LABEL[slot]}</span>
                        <span className={styles.slotId}>{slot}</span>
                      </header>

                      <div className={styles.companionAvatarActions}>
                        <input
                          ref={el => (avatarInputs.current[key] = el)}
                          type="file"
                          accept="image/*,.svg"
                          className={styles.avatarFileInput}
                          aria-label={`为${companionName}上传头像`}
                          onChange={event =>
                            void handleUploadAvatar(selectedWorld.id, slot, event.currentTarget)
                          }
                        />
                        <button
                          type="button"
                          className={styles.secondaryButton}
                          onClick={() => avatarInputs.current[key]?.click()}
                          disabled={avatarPending}
                        >
                          {busy === `avatar-up:${key}`
                            ? <Loader2 className={styles.spinner} size={14} aria-hidden="true" />
                            : '上传头像'}
                        </button>
                        {avatarUrl && (
                          <button
                            type="button"
                            className={styles.secondaryButton}
                            onClick={() => void handleRemoveAvatar(selectedWorld.id, slot)}
                            disabled={avatarPending}
                          >
                            {busy === `avatar-rm:${key}`
                              ? <Loader2 className={styles.spinner} size={14} aria-hidden="true" />
                              : '移除头像'}
                          </button>
                        )}
                      </div>

                      <label className={styles.field}>
                        <span className={styles.fieldLabel}>名字</span>
                        <input
                          className={styles.input}
                          name="name"
                          data-field="name"
                          type="text"
                          placeholder="同伴的名字"
                          value={draft.name}
                          onChange={event => handleDraftChange(selectedWorld.id, slot, 'name', event.target.value)}
                        />
                      </label>

                      <label className={styles.field}>
                        <span className={styles.fieldLabel}>称呼</span>
                        <input
                          className={styles.input}
                          name="pronoun"
                          data-field="pronoun"
                          type="text"
                          placeholder="他 / 她 / 他们"
                          value={draft.pronoun}
                          onChange={event => handleDraftChange(selectedWorld.id, slot, 'pronoun', event.target.value)}
                        />
                      </label>

                      <label className={styles.field}>
                        <span className={styles.fieldLabel}>简介</span>
                        <textarea
                          className={styles.textarea}
                          name="bio"
                          data-field="bio"
                          rows={2}
                          placeholder="一句话介绍这位同伴"
                          value={draft.bio}
                          onChange={event => handleDraftChange(selectedWorld.id, slot, 'bio', event.target.value)}
                        />
                      </label>

                      <label className={styles.field}>
                        <span className={styles.fieldLabel}>性格</span>
                        <textarea
                          className={styles.textarea}
                          name="personality"
                          data-field="personality"
                          rows={3}
                          placeholder="说话方式、脾气、偏好……"
                          value={draft.personality}
                          onChange={event => handleDraftChange(selectedWorld.id, slot, 'personality', event.target.value)}
                        />
                      </label>

                      <div className={styles.companionFoot}>
                        <button
                          type="button"
                          className={styles.primaryButton}
                          data-action="save-companion"
                          onClick={() => void handleSaveCompanion(selectedWorld.id, slot, base)}
                          disabled={saving}
                        >
                          {saving
                            ? <Loader2 className={styles.spinner} size={15} aria-hidden="true" />
                            : <Save size={15} aria-hidden="true" />}
                          {saving ? '保存中…' : '保存'}
                        </button>
                        {savedKey === key ? (
                          <span className={styles.savedNote} role="status">
                            <Check size={13} aria-hidden="true" />
                            已保存
                          </span>
                        ) : null}
                      </div>
                    </article>
                  )
                })}
              </div>
            ) : (
              <p className={styles.emptyState}>先新建一个世界，再来写同伴设定。</p>
            )}
          </section>
        </>
      ) : null}
    </div>
  )
}
