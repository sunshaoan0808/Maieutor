import { expect, it } from 'vitest'
import type { LearningRoadmap } from '../../services/learningRoadmapApi'
import { confirmedAiCourseV2 } from './courseLabel'

const route = (key: string, direction = 'ai_application', confirmed = true) => ({
  confirmed,
  active_version: { id: 1, version: 1, direction_key: direction, confirmed_at: null, auto_shift_unlocked: false },
  stages: [{ nodes: [{ key }] }],
}) as unknown as LearningRoadmap

it('displays the course revision only when V2 nodes and confirmed AI route actually exist', () => {
  expect(confirmedAiCourseV2(route('v2_A01'))).toBe(true)
  expect(confirmedAiCourseV2(route('v1_A01'))).toBe(false)
  expect(confirmedAiCourseV2(route('v2_A01', 'english'))).toBe(false)
  expect(confirmedAiCourseV2(route('v2_A01', 'ai_application', false))).toBe(false)
})
