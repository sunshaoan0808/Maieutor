export interface QuoteDraft {
  title: string
  content: string
  tags: string[]
  saving: boolean
  metadataLoading: boolean
  titleEdited: boolean
  tagsEdited: boolean
}

/** A late AI suggestion may fill untouched fields but never override the
 * learner's manual edits. No AI suggestion is needed to save the note. */
export function mergeQuoteMetadata(
  draft: QuoteDraft,
  suggested: { title?: string; tags?: string[] } | null,
): QuoteDraft {
  if (!suggested) return { ...draft, metadataLoading: false }
  return {
    ...draft,
    title: draft.titleEdited || !suggested.title?.trim() ? draft.title : suggested.title.trim(),
    tags: draft.tagsEdited ? draft.tags :
      suggested.tags?.map(tag => tag.trim()).filter(Boolean).slice(0, 8) ?? draft.tags,
    metadataLoading: false,
  }
}
