import { useQuery } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";
import type { GapCriterionStatus } from "../assessor/skillGapsApi";

export interface WorkerSkillGapCriterion {
  criterion_id: number;
  criterion_description: string;
  status: GapCriterionStatus;
  status_label: string;
  is_required_item: boolean;
  worker_reason: string;
}

export interface WorkerSkillGapNosGroup {
  nos_id: number;
  nos_title: string;
  items: WorkerSkillGapCriterion[];
}

export interface WorkerSkillGapReport {
  assignment_id: number;
  qualification_title: string;
  approved_at: string;
  disclaimer: string;
  nos_groups: WorkerSkillGapNosGroup[];
}

export async function fetchWorkerSkillGaps(): Promise<WorkerSkillGapReport[]> {
  const res = await apiClient.get<ApiEnvelope<WorkerSkillGapReport[]>>("/workers/me/skill-gaps");
  return res.data.data ?? [];
}

export function useWorkerSkillGapsQuery() {
  return useQuery({
    queryKey: ["worker", "skill-gaps"],
    queryFn: fetchWorkerSkillGaps,
  });
}
