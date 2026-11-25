import type { LearningRoadmap } from '../../services/learningRoadmapApi'

/** Course revision and database activation number are different concepts. */
export function confirmedAiCourseV2(roadmap: LearningRoadmap): boolean {
  return roadmap.confirmed === true &&
    roadmap.active_version?.direction_key === 'ai_application' &&
    roadmap.stages.some(stage => stage.nodes.some(node => /^v2_[A-Z]\d{2}$/.test(node.key)))
}
