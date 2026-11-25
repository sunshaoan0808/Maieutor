import { describe, expect, it } from 'vitest'
import { parseSkillFileContent } from './skillImport'

describe('parseSkillFileContent', () => {
  it('parses SKILL.md with YAML frontmatter and avoids reserved slugs', () => {
    const md = `---
name: 论文精读助手
slug: paper-read
description: 拆解论文方法与实验
---
先提炼研究问题、核心方法、消融实验和局限性，然后提出两个批判性问题。`
    const res = parseSkillFileContent('SKILL.md', md)
    expect(res.draft.slug).toBe('paper-read')
    expect(res.draft.name).toBe('论文精读助手')
    expect(res.draft.description).toBe('拆解论文方法与实验')
    expect(res.draft.instructions).toContain('消融实验')
    expect(res.warnings).toEqual([])
  })

  it('renames slug that collides with a builtin command', () => {
    const md = `---\nname: My Mindmap\nslug: mindmap\n---\n按我自己的风格画层级思维导图并给出例题。`
    const res = parseSkillFileContent('mindmap.md', md)
    expect(res.draft.slug).toBe('mindmap-custom')
    expect(res.warnings.length).toBeGreaterThan(0)
  })

  it('parses json skill definitions and rejects short instructions', () => {
    const json = JSON.stringify({
      slug: '/algo_drill',
      name: '算法刷题',
      description: '引导边界分析',
      instructions: '先问时间复杂度目标，再引导推导状态转移方程。',
    })
    const res = parseSkillFileContent('algo.json', json)
    expect(res.draft.slug).toBe('algo_drill')
    expect(res.draft.name).toBe('算法刷题')
    expect(() => parseSkillFileContent('short.md', 'too')).toThrow()
  })
})
