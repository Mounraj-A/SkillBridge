import { useQuery } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope, unwrapEnvelope } from "../../services/errorMapper";

export interface NextStepItem {
  step_key: string;
  priority: number;
  title_key: string;
  description_key: string;
  action_label_key: string;
  link: string;
  count: number | null;
}

export function useNextStepsQuery() {
  return useQuery<NextStepItem[]>({
    queryKey: ["help", "next-steps"],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<NextStepItem[]>>("/help/next-steps");
      return unwrapEnvelope(res.data);
    },
  });
}
