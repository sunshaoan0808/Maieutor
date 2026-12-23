import { useRef, useState, type ChangeEvent } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { RotateCcw, Upload, Trash2, Loader2, Sparkles } from 'lucide-react'
import { Button, Notice, Skeleton, toast } from '../../ui'
import { tr } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import { getChapterH5P, getH5P, generateH5P, uploadH5P, deleteH5P } from './h5pApi'
import { H5PPlayer } from './H5PPlayer'
import s from './H5PSection.module.css'

interface H5PSectionProps {
  chapterId: number
}

export function H5PSection({ chapterId }: H5PSectionProps) {
  const qc = useQueryClient()
  const [pickedId, setPickedId] = useState<number | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const { data: chapterData, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['h5p', chapterId],
    queryFn: () => getChapterH5P(chapterId),
    staleTime: 60_000,
  })

  const items = chapterData?.items ?? []
  const effectiveId: number | null =
    pickedId != null && items.some(item => item.id === pickedId)
      ? pickedId
      : items[0]?.id ?? null
  const currentPackage = items.find(item => item.id === effectiveId) ?? items[0] ?? null

  const { data: packageDetail, isLoading: detailLoading, isError: detailError } = useQuery({
    queryKey: ['h5p-detail', effectiveId],
    queryFn: () => getH5P(effectiveId as number),
    enabled: effectiveId != null,
    staleTime: 60_000,
  })

  const generateMutation = useMutation({
    mutationFn: () => generateH5P(chapterId),
    onSuccess: newPackage => {
      qc.invalidateQueries({ queryKey: ['h5p', chapterId] })
      toast.success(tr('互动课件生成成功'))
      setPickedId(newPackage.id)
    },
    onError: err => {
      toast.error(getApiErrorMessage(err, tr('互动课件生成失败，请稍后重试。')))
    },
  })

  const uploadMutation = useMutation({
    mutationFn: (file: File) => uploadH5P(chapterId, file),
    onSuccess: newPackage => {
      qc.invalidateQueries({ queryKey: ['h5p', chapterId] })
      toast.success(tr('导入成功'))
      setPickedId(newPackage.id)
    },
    onError: err => {
      toast.error(getApiErrorMessage(err, tr('导入失败，请检查文件格式。')))
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => deleteH5P(id),
    onSuccess: (_, deletedId) => {
      qc.invalidateQueries({ queryKey: ['h5p', chapterId] })
      qc.removeQueries({ queryKey: ['h5p-detail', deletedId] })
      if (pickedId === deletedId) setPickedId(null)
      toast.success(tr('已删除'))
    },
    onError: err => {
      toast.error(getApiErrorMessage(err, tr('删除失败，请重试。')))
    },
  })

  const pickFile = () => fileInputRef.current?.click()

  const onFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (file) uploadMutation.mutate(file)
    event.target.value = ''
  }

  const onDelete = (id: number) => {
    if (window.confirm(tr('确定要删除这个互动课件包吗？'))) deleteMutation.mutate(id)
  }

  const busy = generateMutation.isPending || uploadMutation.isPending

  const fileInput = (
    <input
      ref={fileInputRef}
      type="file"
      accept=".h5p"
      className={s.fileInput}
      onChange={onFileChange}
      disabled={uploadMutation.isPending}
    />
  )

  const header = (
    <div className={s.cardHead}>
      <h2 className={s.cardTitle}>
        <Sparkles size={15} aria-hidden style={{ verticalAlign: '-2px', marginRight: '0.375rem' }} />
        {tr('互动课件 · H5P')}
      </h2>
      <p className={s.desc}>{tr('把本章内容做成可玩的互动题包')}</p>
    </div>
  )

  if (isLoading) {
    return (
      <section className={`${s.root} ${s.card}`} aria-label={tr('互动课件')}>
        <div className={s.loadingWrap}>
          <Skeleton width={120} height={24} radius={4} />
          <Skeleton width={200} height={16} radius={4} />
        </div>
      </section>
    )
  }

  if (isError) {
    return (
      <section className={`${s.root} ${s.card}`} aria-label={tr('互动课件')}>
        {header}
        <Notice
          tone="danger"
          title={tr('加载失败')}
          actions={<Button size="sm" onClick={() => refetch()}>{tr('重试')}</Button>}
        >
          {getApiErrorMessage(error, tr('无法加载互动课件列表，请重试。'))}
        </Notice>
      </section>
    )
  }

  if (items.length === 0) {
    return (
      <section className={`${s.root} ${s.card}`} aria-label={tr('互动课件')}>
        {header}
        <div className={s.emptyState}>
          <Button
            variant="primary"
            loading={generateMutation.isPending}
            disabled={busy}
            icon={<Sparkles size={14} />}
            onClick={() => generateMutation.mutate()}
          >
            {generateMutation.isPending ? tr('正在生成…') : tr('AI 生成互动课件')}
          </Button>
          <Button
            variant="secondary"
            icon={<Upload size={14} />}
            onClick={pickFile}
            disabled={busy}
          >
            {tr('导入 .h5p')}
          </Button>
        </div>
        {fileInput}
      </section>
    )
  }

  return (
    <section className={`${s.root} ${s.card}`} aria-label={tr('互动课件')}>
      {header}

      {items.length > 1 && (
        <div className={s.packageChips} role="tablist" aria-label={tr('选择互动课件包')}>
          {items.map(item => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={effectiveId === item.id}
              className={`${s.packageChip} ${effectiveId === item.id ? s.active : ''}`}
              onClick={() => setPickedId(item.id)}
            >
              {item.title}
            </button>
          ))}
        </div>
      )}

      {currentPackage && (
        <div className={s.packageInfo}>
          <div className={s.packageHeader}>
            <h3 className={s.packageTitle}>{currentPackage.title}</h3>
            <span
              className={`${s.sourceBadge} ${
                currentPackage.source === 'ai' ? s.ai : s.import
              }`}
            >
              {currentPackage.source === 'ai' ? tr('AI 生成') : tr('导入')}
            </span>
          </div>
          <div className={s.packageActions}>
            <Button
              variant="secondary"
              size="sm"
              icon={<RotateCcw size={12} />}
              loading={generateMutation.isPending}
              disabled={busy}
              onClick={() => generateMutation.mutate()}
            >
              {tr('重新生成')}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<Upload size={12} />}
              loading={uploadMutation.isPending}
              disabled={busy}
              onClick={pickFile}
            >
              {tr('导入 .h5p')}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              className={s.danger}
              icon={<Trash2 size={12} />}
              loading={deleteMutation.isPending}
              disabled={busy}
              onClick={() => onDelete(currentPackage.id)}
            >
              {tr('删除')}
            </Button>
          </div>
        </div>
      )}
      {fileInput}

      <div className={s.playerWrap}>
        {detailLoading ? (
          <div className={s.loadingWrap}>
            <Loader2 size={24} className={s.spinner} aria-hidden />
            <span>{tr('加载题目中…')}</span>
          </div>
        ) : detailError ? (
          <Notice
            tone="danger"
            title={tr('加载失败')}
            actions={
              <Button
                size="sm"
                onClick={() => qc.invalidateQueries({ queryKey: ['h5p-detail', effectiveId] })}
              >
                {tr('重试')}
              </Button>
            }
          >
            {tr('无法加载互动课件内容，请重试。')}
          </Notice>
        ) : packageDetail ? (
          <H5PPlayer content={packageDetail.content} assetBase={packageDetail.asset_base} />
        ) : (
          <div className={s.loadingWrap}>
            <span>{tr('请选择一个互动课件包')}</span>
          </div>
        )}
      </div>
    </section>
  )
}
