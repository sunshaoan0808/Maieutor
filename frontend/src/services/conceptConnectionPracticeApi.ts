import { apiFetch } from './apiClient'

export type ConnectionMode = 'explain' | 'self_connect' | 'cloze'
export type ConnectionVerdict = 'correct' | 'partial' | 'incorrect' | 'unverified'

export type ConnectionCard =
  | { available: false; reason: string }
  | {
      available: true
      edge_id: number
      mode: ConnectionMode
      target: { id: number; name: string }
      prerequisite: { id: number; name: string }
      prompt: string
      reference: string
      evidence: Array<{ kind: string; id: number; title: string; route?: string }>
      is_mastery_evidence: false
    }

export interface ConnectionResult {
  event_id: number
  edge_id: number
  mode: 'self_connect' | 'cloze'
  answer: string
  verdict: ConnectionVerdict
  feedback: string
  reference: string
  ai_used: boolean
  revoked: boolean
  count_for_mastery: false
}

export async function startConnectionPractice(
  text: string, mode: ConnectionMode,
): Promise<ConnectionCard> {
  return apiFetch<ConnectionCard>('/api/concepts/connection-practice/start', {
    method: 'POST', body: JSON.stringify({ text, mode }),
  })
}

export async function submitConnectionPractice(
  args: {
    edge_id: number
    mode: 'self_connect' | 'cloze'
    answer: string
    attempt_id: string
    use_ai: boolean
  },
): Promise<ConnectionResult> {
  return apiFetch<ConnectionResult>('/api/concepts/connection-practice/submit', {
    method: 'POST', body: JSON.stringify(args),
  })
}

export async function undoConnectionPractice(attemptId: string): Promise<void> {
  await apiFetch(`/api/concepts/connection-practice/attempts/${encodeURIComponent(attemptId)}`, {
    method: 'DELETE',
  })
}
