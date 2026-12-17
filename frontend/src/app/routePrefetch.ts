export type RouteChunkLoader = () => Promise<unknown>

// Keep idle prefetch light: Courses/Review are small chunks shared with recents.
// Heavy pages (Editor/Markdown/Materials/Coach) stay on-demand so mobile doesn't
// download ~1.5 MB of route chunks before the user asks for them.
const IDLE_ROUTE_LOADERS: ReadonlyArray<RouteChunkLoader> = [
  () => import('../features/courses/CoursesPage'),
  () => import('../features/review/ReviewPage'),
]

export function createRoutePrefetcher(
  loaders: ReadonlyArray<RouteChunkLoader> = IDLE_ROUTE_LOADERS,
): () => void {
  let requested = false
  const warmRouteChunks = () => {
    for (const load of loaders) {
      try {
        void load().catch(() => {})
      } catch {
        // Prefetch is best-effort; navigation will still request the chunk.
      }
    }
  }
  return function prefetchHighFrequencyRoutes(): void {
    if (requested || typeof window === 'undefined') return
    requested = true
    if (typeof window.requestIdleCallback === 'function') {
      window.requestIdleCallback(warmRouteChunks, { timeout: 1500 })
    } else {
      window.setTimeout(warmRouteChunks, 0)
    }
  }
}

/** Warm the most-used route chunks once, after the shell is interactive. */
export const prefetchHighFrequencyRoutes = createRoutePrefetcher()
