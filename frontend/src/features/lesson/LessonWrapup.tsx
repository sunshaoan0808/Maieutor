import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Quote, Sparkles } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Button, Notice } from '../../ui'
import { tr } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import { generateChapterWrapup, getChapterWrapup } from '../../services/wrapupApi'
import s from './lessonWrapup.module.css'

interface Props {
  chapterId: number
}

/**
 * 结课三件套。刻意做成只读：没有输入框、没有回复建议，
 * 学生看完就能走——这是"课后有人在背后聊你"的痕迹，不是又一个聊天窗口。
 */
export function LessonWrapup({ chapterId }: Props) {
  const queryClient = useQueryClient()
  const key = ['lesson-wrapup', chapterId]

  const query = useQuery({
    queryKey: key,
    queryFn: () => getChapterWrapup(chapterId),
    staleTime: 60_000,
  })

  const create = useMutation({
    mutationFn: (force: boolean) => generateChapterWrapup(chapterId, force),
    onSuccess: (data) => queryClient.setQueryData(key, data),
    onError: () => {
      void queryClient.invalidateQueries({ queryKey: key })
    },
  })

  const wrapup = create.data ?? query.data ?? null
  const busy = create.isPending
  const error = create.error ?? query.error

  if (query.isLoading && !wrapup) {
    return (
      <div className={s.wrap} aria-busy="true">
        <p className={s.empty}>{tr('正在读取这一课的回顾…')}</p>
      </div>
    )
  }

  if (!wrapup) {
    return (
      <div className={s.wrap}>
        <div className={s.block}>
          <h3 className={s.blockTitle}>
            <Sparkles size={13} aria-hidden />
            {tr('结课回顾')}
          </h3>
          <p className={s.empty}>
            {tr(
              '生成后你会看到三样东西：这一课你真正卡在哪的自述、两位同伴下课后怎么聊你、以及下回从这里接着问的那句话。',
            )}
          </p>
          {error && (
            <Notice tone="danger" title={tr('读取回顾失败')}>
              {getApiErrorMessage(error, tr('请稍后重试。'))}
            </Notice>
          )}
          <div className={s.actions}>
            <Button
              size="sm"
              variant="editorial"
              loading={busy}
              disabled={busy}
              onClick={() => create.mutate(false)}
            >
              {busy ? tr('正在生成…') : tr('生成结课回顾')}
            </Button>
          </div>
          <p className={s.note}>
            {tr('用的是这一课的要点、你的错题和划线，不会编本节没有的内容。')}
          </p>
        </div>
      </div>
    )
  }

  return (
    <div className={s.wrap}>
      {wrapup.next_hook && (
        <div className={s.block}>
          <h3 className={s.blockTitle}>
            <Quote size={13} aria-hidden />
            {tr('下回从这里接着问')}
          </h3>
          <p className={s.hook}>{wrapup.next_hook}</p>
        </div>
      )}

      {wrapup.diary_md && (
        <div className={s.block}>
          <h3 className={s.blockTitle}>{tr('我这一课')}</h3>
          <p className={s.diary}>{wrapup.diary_md}</p>
          {wrapup.degraded && (
            <p className={s.note}>{tr('续接点有一句没在材料里找到出处，已标注出来。')}</p>
          )}
        </div>
      )}

      {wrapup.group_lines.length > 0 && (
        <div className={s.block} aria-label={tr('同伴下课后')}>
          <h3 className={s.blockTitle}>
            <span>{tr('他们下课后聊你')}</span>
            <Link
              to={`/recess/group?chapter=${chapterId}`}
              style={{
                marginLeft: 'auto',
                flex: 'none',
                color: 'var(--mx-text-3)',
                fontSize: 'var(--mx-type-caption)',
                letterSpacing: 0,
                textTransform: 'none',
                textDecoration: 'underline',
                textDecorationColor: 'var(--mx-border-strong)',
                textUnderlineOffset: '3px',
              }}
            >
              {tr('单独看')}
            </Link>
          </h3>
          <ul className={s.chat} aria-readonly="true">
            {wrapup.group_lines.map((line, index) => (
              <li key={`${line.speaker}-${index}`} className={s.line}>
                <span className={s.speaker}>{line.speaker}</span>
                <span className={s.bubble}>{line.text}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {error && (
        <Notice tone="danger" title={tr('回顾没有更新')}>
          {getApiErrorMessage(error, tr('请稍后重试。'))}
        </Notice>
      )}

      <div className={s.actions}>
        <Button
          size="sm"
          loading={busy}
          disabled={busy}
          onClick={() => create.mutate(true)}
        >
          {busy ? tr('正在重写…') : tr('换个说法重写')}
        </Button>
      </div>
    </div>
  )
}
