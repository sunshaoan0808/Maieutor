import { apiFetch } from './apiClient'

export type LearnerGender = 'female' | 'male' | 'other' | 'unspecified'

export type TeachingLanguage =
  | 'zh-CN'
  | 'en-US'
  | 'ja-JP'
  | 'ko-KR'
  | 'fr-FR'
  | 'de-DE'
  | 'es-ES'
  | 'pt-BR'

export type KnowledgeLevel = 'unknown' | 'beginner' | 'intermediate' | 'advanced'

export interface LearnerProfile {
  id: number
  name: string
  gender: LearnerGender
  teaching_language: TeachingLanguage
  occupation?: string
  knowledge_level?: KnowledgeLevel
  learning_goal?: string
  is_active: boolean
}

export interface ProfilesState {
  profiles: LearnerProfile[]
  active_profile_id: number | null
  max_profiles: number
}

export const GENDER_OPTIONS: { value: LearnerGender; label: string }[] = [
  { value: 'female', label: '女' },
  { value: 'male', label: '男' },
  { value: 'other', label: '其他' },
  { value: 'unspecified', label: '不透露' },
]

export const LEVEL_OPTIONS: { value: KnowledgeLevel; label: string }[] = [
  { value: 'unknown', label: '不确定' },
  { value: 'beginner', label: '入门' },
  { value: 'intermediate', label: '进阶' },
  { value: 'advanced', label: '熟练' },
]

export const LANGUAGE_OPTIONS: { value: TeachingLanguage; label: string }[] = [
  { value: 'zh-CN', label: '简体中文' },
  { value: 'en-US', label: 'English' },
  { value: 'ja-JP', label: '日本語' },
  { value: 'ko-KR', label: '한국어' },
  { value: 'fr-FR', label: 'Français' },
  { value: 'de-DE', label: 'Deutsch' },
  { value: 'es-ES', label: 'Español' },
  { value: 'pt-BR', label: 'Português' },
]

const PATH = '/api/profiles'

export function listProfiles(): Promise<ProfilesState> {
  return apiFetch<ProfilesState>(PATH)
}

export function createProfile(input: {
  name: string
  gender?: LearnerGender
  teaching_language?: TeachingLanguage
  occupation?: string
  knowledge_level?: KnowledgeLevel
  learning_goal?: string
}): Promise<ProfilesState> {
  return apiFetch<ProfilesState>(PATH, {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function updateProfile(
  id: number,
  input: {
    name?: string
    gender?: LearnerGender
    teaching_language?: TeachingLanguage
    occupation?: string
    knowledge_level?: KnowledgeLevel
    learning_goal?: string
  }
): Promise<ProfilesState> {
  return apiFetch<ProfilesState>(`${PATH}/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(input),
  })
}

export function activateProfile(id: number): Promise<ProfilesState> {
  return apiFetch<ProfilesState>(`${PATH}/${id}/activate`, {
    method: 'POST',
  })
}
