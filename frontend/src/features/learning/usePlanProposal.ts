import { useQuery } from '@tanstack/react-query'
import { getStudyPlanProposal } from '../../services/planProposalApi'

export function usePlanProposal(id: number | null) {
  return useQuery({
    queryKey: ['plan-proposals', id],
    queryFn: () => getStudyPlanProposal(id!),
    enabled: id != null,
    staleTime: 0,
  })
}
