import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from 'd3-force'

/*
 * Force layout for the knowledge graph. d3-force does the physics; this
 * wrapper owns what the product needs on top:
 *   - positions survive data refreshes (confirming an edge must not reshuffle
 *     the map), new concepts are born next to a neighbour that's already placed;
 *   - the simulation never runs on its own timer: the canvas ticks it once per
 *     frame and stops drawing when it has settled;
 *   - a seeded random source, so tests are deterministic.
 */

export interface LayoutNode extends SimulationNodeDatum {
  id: number
  r: number
  /** ms timestamp the node entered the layout, for the grow-in animation */
  born: number
}

export interface LayoutLink extends SimulationLinkDatum<LayoutNode> {
  id: number
}

export interface LayoutInput {
  nodes: Array<{ id: number; r: number }>
  links: Array<{ id: number; from: number; to: number }>
}

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5))

/** mulberry32 — tiny seeded PRNG */
export function seededRandom(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

export class ForceLayout {
  readonly byId = new Map<number, LayoutNode>()
  nodes: LayoutNode[] = []
  links: LayoutLink[] = []
  private readonly sim: Simulation<LayoutNode, LayoutLink>
  private readonly linkForce = forceLink<LayoutNode, LayoutLink>([])
    .id(n => n.id)
    .distance(l => 36 + (l.source as LayoutNode).r + (l.target as LayoutNode).r)
  private readonly random: () => number
  private dragging = false

  constructor(seed = 20260929) {
    this.random = seededRandom(seed)
    this.sim = forceSimulation<LayoutNode, LayoutLink>([])
      .stop()
      .randomSource(seededRandom(seed ^ 0x9e3779b9))
      .alphaMin(0.004)
      .alphaDecay(0.028)
      .velocityDecay(0.38)
      .force(
        'charge',
        forceManyBody<LayoutNode>()
          .strength(n => -70 - n.r * 9)
          .distanceMax(620)
          .theta(0.9),
      )
      .force('link', this.linkForce)
      .force('collide', forceCollide<LayoutNode>(n => n.r + 5).strength(0.85))
      // Gentle gravity keeps islands and loose concepts in orbit instead of drifting off.
      .force('x', forceX<LayoutNode>(0).strength(0.045))
      .force('y', forceY<LayoutNode>(0).strength(0.045))
  }

  /**
   * Reconcile with a new node/link set. Returns how much changed so the
   * caller can decide whether the camera should follow the new layout.
   */
  setData(input: LayoutInput, now = 0): { added: number; removed: number; linksChanged: boolean } {
    const first = this.nodes.length === 0
    const nextIds = new Set(input.nodes.map(n => n.id))
    let removed = 0
    for (const id of this.byId.keys()) {
      if (!nextIds.has(id)) {
        this.byId.delete(id)
        removed += 1
      }
    }

    const neighbours = new Map<number, number[]>()
    for (const l of input.links) {
      if (!neighbours.has(l.from)) neighbours.set(l.from, [])
      if (!neighbours.has(l.to)) neighbours.set(l.to, [])
      neighbours.get(l.from)!.push(l.to)
      neighbours.get(l.to)!.push(l.from)
    }

    const spread = first ? 0 : this.radius()
    const fresh: LayoutNode[] = []
    this.nodes = input.nodes.map((n, i) => {
      const existing = this.byId.get(n.id)
      if (existing) {
        existing.r = n.r
        return existing
      }
      const node: LayoutNode = { id: n.id, r: n.r, born: now }
      if (first) {
        // Phyllotaxis: an even disc to relax from, heaviest concepts near the middle.
        const rad = 14 * Math.sqrt(i + 0.5)
        node.x = rad * Math.cos(i * GOLDEN_ANGLE)
        node.y = rad * Math.sin(i * GOLDEN_ANGLE)
      } else {
        fresh.push(node)
      }
      this.byId.set(n.id, node)
      return node
    })

    // Newcomers start beside a neighbour that already has a place (possibly an
    // earlier newcomer, so chains grow outward), else on the rim.
    for (const node of fresh) {
      const anchor = (neighbours.get(node.id) ?? [])
        .map(id => this.byId.get(id))
        .find(n => n !== undefined && n.x !== undefined)
      const angle = this.random() * Math.PI * 2
      if (anchor) {
        const d = 24 + anchor.r + node.r
        node.x = anchor.x! + Math.cos(angle) * d
        node.y = anchor.y! + Math.sin(angle) * d
      } else {
        const d = spread * (0.85 + this.random() * 0.3) + 40
        node.x = Math.cos(angle) * d
        node.y = Math.sin(angle) * d
      }
    }

    const previous = new Set(this.links.map(l => l.id))
    this.links = input.links
      .filter(l => this.byId.has(l.from) && this.byId.has(l.to))
      .map(l => ({ id: l.id, source: l.from, target: l.to }))
    const linksChanged = this.links.length !== previous.size || this.links.some(l => !previous.has(l.id))

    this.sim.nodes(this.nodes)
    this.linkForce.links(this.links)

    const added = first ? this.nodes.length : fresh.length
    if (first) this.sim.alpha(1)
    else if (added || removed) this.reheat(Math.min(0.8, 0.3 + (added + removed) / Math.max(8, this.nodes.length)))
    else if (linksChanged) this.reheat(0.22)
    return { added, removed, linksChanged }
  }

  /** Run ticks synchronously (before the first paint, or to finish instantly). */
  warm(ticks: number) {
    for (let i = 0; i < ticks && this.active; i += 1) this.sim.tick()
  }

  /** Advance one frame. Returns whether anything moved. */
  tick(): boolean {
    if (!this.active) return false
    this.sim.tick()
    return true
  }

  get active(): boolean {
    return this.dragging || this.sim.alpha() >= this.sim.alphaMin()
  }

  reheat(alpha = 0.3) {
    if (this.sim.alpha() < alpha) this.sim.alpha(alpha)
  }

  dragStart(id: number) {
    const n = this.byId.get(id)
    if (!n) return
    this.dragging = true
    n.fx = n.x
    n.fy = n.y
    this.sim.alphaTarget(0.16)
    this.reheat(0.16)
  }

  dragTo(id: number, x: number, y: number) {
    const n = this.byId.get(id)
    if (!n) return
    n.fx = x
    n.fy = y
  }

  dragEnd(id: number) {
    const n = this.byId.get(id)
    if (n) {
      n.fx = null
      n.fy = null
    }
    this.dragging = false
    this.sim.alphaTarget(0)
  }

  /** Start over from a fresh disc (“重新布局”). */
  shuffle(now = 0) {
    this.nodes.forEach((n, i) => {
      const rad = 14 * Math.sqrt(i + 0.5)
      const a = i * GOLDEN_ANGLE + this.random() * 0.6
      n.x = rad * Math.cos(a)
      n.y = rad * Math.sin(a)
      n.vx = 0
      n.vy = 0
      n.born = now
    })
    this.sim.alpha(1)
  }

  bounds(ids?: Iterable<number>): { minX: number; minY: number; maxX: number; maxY: number } | null {
    const list = ids ? [...ids].map(id => this.byId.get(id)).filter((n): n is LayoutNode => !!n) : this.nodes
    if (!list.length) return null
    let minX = Infinity
    let minY = Infinity
    let maxX = -Infinity
    let maxY = -Infinity
    for (const n of list) {
      minX = Math.min(minX, n.x! - n.r)
      minY = Math.min(minY, n.y! - n.r)
      maxX = Math.max(maxX, n.x! + n.r)
      maxY = Math.max(maxY, n.y! + n.r)
    }
    return { minX, minY, maxX, maxY }
  }

  /** Rough radius of the current layout, for placing loose newcomers. */
  private radius(): number {
    const b = this.bounds()
    if (!b) return 0
    return Math.max(b.maxX - b.minX, b.maxY - b.minY) / 2
  }
}
