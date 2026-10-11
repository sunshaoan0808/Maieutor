import { describe, expect, it } from 'vitest'
import { ForceLayout, seededRandom } from './forceLayout'

function settle(layout: ForceLayout) {
  layout.warm(2000)
}

const dist = (layout: ForceLayout, a: number, b: number) => {
  const p = layout.byId.get(a)!
  const q = layout.byId.get(b)!
  return Math.hypot(p.x! - q.x!, p.y! - q.y!)
}

describe('seededRandom', () => {
  it('is deterministic per seed', () => {
    const a = seededRandom(7)
    const b = seededRandom(7)
    expect([a(), a(), a()]).toEqual([b(), b(), b()])
  })
})

describe('ForceLayout', () => {
  const chain = {
    nodes: [1, 2, 3, 4, 5, 6].map(id => ({ id, r: 6 })),
    links: [
      { id: 1, from: 1, to: 2 },
      { id: 2, from: 2, to: 3 },
    ],
  }

  it('settles, pulls linked concepts together and keeps nodes apart', () => {
    const layout = new ForceLayout()
    layout.setData(chain)
    settle(layout)
    expect(layout.active).toBe(false)
    expect(dist(layout, 1, 2)).toBeLessThan(dist(layout, 1, 5))
    for (const a of layout.nodes) {
      for (const b of layout.nodes) {
        if (a.id < b.id) expect(dist(layout, a.id, b.id)).toBeGreaterThan(a.r + b.r)
      }
    }
  })

  it('is reproducible', () => {
    const a = new ForceLayout()
    const b = new ForceLayout()
    a.setData(chain)
    b.setData(chain)
    settle(a)
    settle(b)
    expect(a.nodes.map(n => [n.x, n.y])).toEqual(b.nodes.map(n => [n.x, n.y]))
  })

  it('keeps positions when only review status changes, and reports no change', () => {
    const layout = new ForceLayout()
    layout.setData(chain)
    settle(layout)
    const before = layout.nodes.map(n => [n.id, n.x, n.y])
    const change = layout.setData(chain)
    expect(change).toEqual({ added: 0, removed: 0, linksChanged: false })
    expect(layout.active).toBe(false)
    expect(layout.nodes.map(n => [n.id, n.x, n.y])).toEqual(before)
  })

  it('places a newcomer next to its neighbour and reheats gently', () => {
    const layout = new ForceLayout()
    layout.setData(chain)
    settle(layout)
    const change = layout.setData(
      { nodes: [...chain.nodes, { id: 7, r: 6 }], links: [...chain.links, { id: 3, from: 3, to: 7 }] },
      1000,
    )
    expect(change.added).toBe(1)
    expect(change.linksChanged).toBe(true)
    expect(layout.active).toBe(true)
    expect(dist(layout, 3, 7)).toBeLessThan(60)
    expect(layout.byId.get(7)!.born).toBe(1000)
  })

  it('pins a dragged node and lets it go afterwards', () => {
    const layout = new ForceLayout()
    layout.setData(chain)
    settle(layout)
    layout.dragStart(1)
    layout.dragTo(1, 500, -500)
    for (let i = 0; i < 20; i += 1) layout.tick()
    expect(layout.byId.get(1)).toMatchObject({ x: 500, y: -500 })
    expect(layout.active).toBe(true)
    layout.dragEnd(1)
    expect(layout.byId.get(1)!.fx).toBeNull()
    settle(layout)
    expect(layout.active).toBe(false)
  })

  it('drops removed concepts and their links', () => {
    const layout = new ForceLayout()
    layout.setData(chain)
    const change = layout.setData({ nodes: chain.nodes.filter(n => n.id !== 2), links: chain.links })
    expect(change.removed).toBe(1)
    expect(layout.byId.has(2)).toBe(false)
    expect(layout.links).toEqual([])
  })
})
