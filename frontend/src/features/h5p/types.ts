/** H5P 互动课件相关类型定义 */

export interface H5PChapterItem {
  id: number
  title: string
  main_library: string
  source: 'ai' | 'upload'
  created_at: string
}

export interface H5PChapterListResponse {
  items: H5PChapterItem[]
}

export interface H5PPackageDetail {
  id: number
  chapter_id: number
  title: string
  main_library: string
  source: 'ai' | 'upload'
  h5p: Record<string, unknown>
  content: Record<string, unknown>
  asset_base: string
}

export interface H5PTrueFalseBehaviour {
  enableRetry?: boolean
  enableSolutionsButton?: boolean
  feedbackOnCorrect?: string
  feedbackOnWrong?: string
}

export interface H5PTrueFalseParams {
  statement: string
  correct?: 'true' | 'false' | boolean
  behaviour?: H5PTrueFalseBehaviour
  l10n?: {
    true?: string
    false?: string
  }
}

export interface H5PMultiChoiceAnswer {
  text: string
  correct?: boolean
  tipsAndFeedback?: {
    chosenFeedback?: string
    notChosenFeedback?: string
  }
}

export interface H5PMultiChoiceParams {
  question: string
  answers: H5PMultiChoiceAnswer[]
  UI?: {
    checkAnswerButton?: string
    showSolutionButton?: string
    tryAgainButton?: string
  }
  behaviour?: H5PTrueFalseBehaviour
  l10n?: {
    correct?: string
    incorrect?: string
    shouldSelect?: string
    shouldSelectOne?: string
  }
}

export interface H5PBlanksParams {
  text: string
  questions?: string[]
  behaviour?: H5PTrueFalseBehaviour
  l10n?: {
    checkAnswer?: string
    showSolution?: string
    tryAgain?: string
    correctText?: string
    incorrectText?: string
  }
}

export interface H5POverallFeedback {
  from: number
  to: number
  feedback: string
}

export interface H5PQuestion {
  library: string
  params: Record<string, unknown>
}

export interface H5PPlayerProps {
  content: Record<string, unknown>
  assetBase?: string
  onCompleted?: (score: number) => void
}
