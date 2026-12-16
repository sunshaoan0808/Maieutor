import { useEffect, useState } from 'react'
import { Copy, Loader2, Package, RefreshCw, Search, Trash2, X } from 'lucide-react'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  listAgora,
  publishWorld,
  deleteListing,
  copyListing,
  type AgoraListing,
  type AgoraListResponse,
} from '../../services/agoraApi'
import { listWorlds, type World } from '../../services/worldsApi'
import styles from './AgoraPage.module.css'

interface Props {
  onOpenWorlds?: () => void
}

const SLOT_LABELS: Record<string, string> = {
  npc_a: '同伴一',
  npc_b: '同伴二',
  npc_c: '同伴三',
}

export default function AgoraPage({ onOpenWorlds }: Props) {
  const [listings, setListings] = useState<AgoraListing[]>([])
  const [myWorlds, setMyWorlds] = useState<World[]>([])
  const [loading, setLoading] = useState(true)
  const [searchLoading, setSearchLoading] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [statusMessage, setStatusMessage] = useState<string | null>(null)
  const [publishWorldId, setPublishWorldId] = useState<number | null>(null)

  // Load initial data
  const loadListings = async (q?: string) => {
    try {
      const data: AgoraListResponse = await listAgora(q)
      setListings(data.listings)
      setLoadError(null)
    } catch (error) {
      setLoadError(getApiErrorMessage(error, '市集加载失败，请稍后再试'))
    } finally {
      setLoading(false)
      setSearchLoading(false)
    }
  }

  const loadMyWorlds = async () => {
    try {
      const data = await listWorlds()
      setMyWorlds(data.worlds)
    } catch {
      // Ignore error, publish will be disabled
    }
  }

  useEffect(() => {
    loadListings()
    loadMyWorlds()
  }, [])

  const busy = busyAction !== null || searchLoading

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault()
    if (busy) return
    setSearchLoading(true)
    await loadListings(searchQuery.trim() || undefined)
  }

  const handleRetry = async () => {
    if (busy) return
    setSearchLoading(true)
    await loadListings(searchQuery.trim() || undefined)
  }

  const handlePublish = async () => {
    if (!publishWorldId || busy) return
    setBusyAction(`publish:${publishWorldId}`)
    setStatusMessage(null)
    try {
      const listing = await publishWorld(publishWorldId)
      setStatusMessage(`已发布：${listing.name}`)
      await loadListings(searchQuery.trim() || undefined)
    } catch (error) {
      setStatusMessage(getApiErrorMessage(error, '发布失败，请稍后再试'))
    } finally {
      setBusyAction(null)
    }
  }

  const handleCopy = async (listing: AgoraListing) => {
    if (busy) return
    setBusyAction(`copy:${listing.id}`)
    setStatusMessage(null)
    try {
      const newWorld = await copyListing(listing.id)
      setStatusMessage(`已搬到你的世界：${newWorld.name}`)
    } catch (error) {
      setStatusMessage(getApiErrorMessage(error, '复制失败，请稍后再试'))
    } finally {
      setBusyAction(null)
    }
  }

  const handleDelete = async (listing: AgoraListing) => {
    if (busy) return
    setBusyAction(`delete:${listing.id}`)
    setStatusMessage(null)
    try {
      await deleteListing(listing.id)
      setListings(prev => prev.filter(l => l.id !== listing.id))
      setStatusMessage('已下架')
    } catch (error) {
      setStatusMessage(getApiErrorMessage(error, '下架失败，请稍后再试'))
    } finally {
      setBusyAction(null)
    }
  }

  const handleGoToWorlds = () => {
    onOpenWorlds?.()
    setStatusMessage(null)
  }

  const clearStatus = () => setStatusMessage(null)

  if (loading) {
    return (
      <div className={styles.page}>
        <header className={styles.pageHeader}>
          <div className={styles.pageHeading}>
            <span className={styles.eyebrow}>AGORA</span>
            <h1 className={styles.pageTitle}>市集</h1>
          </div>
        </header>
        <p className={styles.description}>拿来别人的世界，或把自己的世界放上来。</p>
        <p className={styles.loadingState} role="status">
          <span className={styles.loadingRow}>
            <Loader2 className={styles.spinner} size={16} aria-hidden="true" />
            正在逛市集…
          </span>
        </p>
      </div>
    )
  }

  return (
    <div className={styles.page}>
      <header className={styles.pageHeader}>
        <div className={styles.pageHeading}>
          <span className={styles.eyebrow}>AGORA</span>
          <h1 className={styles.pageTitle}>市集</h1>
        </div>
      </header>

      <p className={styles.description}>拿来别人的世界，或把自己的世界放上来。</p>

      {statusMessage && (
        <div className={styles.statusBar} role="status">
          <span>{statusMessage}</span>
          {statusMessage.startsWith('已搬到你的世界') && (
            <button
              type="button"
              className={styles.secondaryButton}
              onClick={handleGoToWorlds}
            >
              去我的世界
            </button>
          )}
          <button
            type="button"
            className={styles.dismissButton}
            onClick={clearStatus}
            aria-label="关闭提示"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      )}

      {/* 发布区 */}
      <section className={styles.section} aria-label="发布到市集">
        <h2 className={styles.sectionTitle}>
          <Package size={18} aria-hidden="true" />
          发布到市集
        </h2>
        <div className={styles.publishRow}>
          <select
            className={styles.select}
            aria-label="选择要发布的世界"
            value={publishWorldId ?? ''}
            onChange={e => setPublishWorldId(e.target.value ? Number(e.target.value) : null)}
            disabled={myWorlds.length === 0 || busy}
          >
            <option value="">选择要发布的世界</option>
            {myWorlds.map(world => (
              <option key={world.id} value={world.id}>
                {world.name || '未命名世界'}
              </option>
            ))}
          </select>
          <button
            type="button"
            className={styles.primaryButton}
            onClick={handlePublish}
            disabled={!publishWorldId || myWorlds.length === 0 || busy}
          >
            {busyAction?.startsWith('publish:') ? (
              <Loader2 className={styles.spinner} size={15} aria-hidden="true" />
            ) : (
              <Package size={15} aria-hidden="true" />
            )}
            {busyAction?.startsWith('publish:') ? '发布中…' : '发布到市集'}
          </button>
        </div>
        {myWorlds.length === 0 && (
          <p className={styles.hint}>你还没有世界，先去创建一个吧。</p>
        )}
      </section>

      {/* 搜索 */}
      <section className={styles.section} aria-label="搜索市集">
        <form className={styles.searchForm} onSubmit={handleSearch}>
          <label htmlFor="agora-search" className={styles.visuallyHidden}>
            搜索市集
          </label>
          <div className={styles.searchInputWrapper}>
            <Search className={styles.searchIcon} size={18} aria-hidden="true" />
            <input
              id="agora-search"
              aria-label="搜索市集"
              className={styles.searchInput}
              type="search"
              placeholder="搜索世界标题或背景"
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
              maxLength={100}
              disabled={busy}
            />
          </div>
          <button
            type="submit"
            className={styles.secondaryButton}
            disabled={busy}
          >
            {searchLoading ? (
              <Loader2 className={styles.spinner} size={15} aria-hidden="true" />
            ) : (
              '搜索'
            )}
          </button>
        </form>
      </section>

      {/* 列表 */}
      <section className={styles.section} aria-label="市集列表">
        <h2 className={styles.sectionTitle}>市集列表</h2>

        {loadError ? (
          <div className={styles.noticeError} role="alert">
            <span>{loadError}</span>
            <button
              type="button"
              className={styles.inlineRetry}
              onClick={handleRetry}
              disabled={busy}
            >
              <RefreshCw size={14} aria-hidden="true" />
              重试
            </button>
          </div>
        ) : listings.length === 0 ? (
          <p className={styles.emptyState}>市集还空着。先把你的世界放上来吧。</p>
        ) : (
          <ul className={styles.listingGrid} role="list">
            {listings.map(listing => (
              <li key={listing.id} className={styles.listingCard}>
                <div className={styles.cardHeader}>
                  <h3 className={styles.cardName}>{listing.name || '未命名世界'}</h3>
                  {listing.is_mine && (
                    <span className={styles.mineChip}>我的发布</span>
                  )}
                </div>

                <ul className={styles.companionList} aria-label="三位同伴">
                  {listing.companions.map(comp => (
                    <li key={comp.slot} className={styles.companionItem}>
                      <span className={styles.companionSlot}>{SLOT_LABELS[comp.slot] ?? comp.slot}</span>
                      <span className={styles.companionName}>
                        {comp.name || '未命名'}
                      </span>
                    </li>
                  ))}
                </ul>

                {listing.story && (
                  <p className={styles.cardStory}>{listing.story}</p>
                )}

                <div className={styles.cardActions}>
                  <button
                    type="button"
                    className={styles.primaryButton}
                    onClick={() => handleCopy(listing)}
                    disabled={busy}
                  >
                    {busyAction === `copy:${listing.id}` ? (
                      <Loader2 className={styles.spinner} size={15} aria-hidden="true" />
                    ) : (
                      <Copy size={15} aria-hidden="true" />
                    )}
                    {busyAction === `copy:${listing.id}` ? '复制中…' : '拿来用'}
                  </button>
                  {listing.is_mine && (
                    <button
                      type="button"
                      className={styles.dangerButton}
                      onClick={() => handleDelete(listing)}
                      disabled={busy}
                    >
                      {busyAction === `delete:${listing.id}` ? (
                        <Loader2 className={styles.spinner} size={15} aria-hidden="true" />
                      ) : (
                        <Trash2 size={15} aria-hidden="true" />
                      )}
                      {busyAction === `delete:${listing.id}` ? '下架中…' : '下架'}
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
