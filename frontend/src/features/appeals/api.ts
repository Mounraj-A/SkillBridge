import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope, unwrapEnvelope } from "../../services/errorMapper";

export type AppealSubjectType = "REPORT_DECISION" | "GAP_RESULT" | "TRAINING_PLAN" | "OTHER";
export type OtherAppealCategory = "access" | "scheduling" | "data" | "other";
export type AppealStatus = "OPEN" | "UNDER_REVIEW" | "RESPONDED" | "CLOSED" | "WITHDRAWN";

export interface WorkerAppeal {
  id: number;
  assignment_id: number;
  qualification_code: string;
  qualification_title: string;
  subject_type: AppealSubjectType;
  category: OtherAppealCategory | null;
  subject_ref: string | null;
  reason: string;
  status: AppealStatus;
  response_text: string | null;
  responded_at: string | null;
  closed_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  disclaimer: string;
}

export interface AppealEvent {
  id: number;
  appeal_id: number;
  from_status: string | null;
  to_status: string;
  actor_id: number;
  role: string;
  note: string | null;
  at: string;
}

export interface HandlerAppeal extends WorkerAppeal {
  worker_id: number;
  worker_display_name: string;
  assigned_to: number | null;
  internal_note: string | null;
  responded_by: number | null;
  events: AppealEvent[];
}

export function useWorkerAppealsQuery() {
  return useQuery<WorkerAppeal[]>({
    queryKey: ["worker", "appeals"],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<WorkerAppeal[]>>("/workers/me/appeals");
      return unwrapEnvelope(res.data);
    },
  });
}

export function useCreateWorkerAppealMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: {
      assignment_id: number;
      subject_type: AppealSubjectType;
      category?: OtherAppealCategory | null;
      subject_ref?: string | null;
      reason: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<WorkerAppeal>>("/workers/me/appeals", payload);
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worker", "appeals"] });
      void qc.invalidateQueries({ queryKey: ["notifications"] });
    },
  });
}

export function useWithdrawWorkerAppealMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { appealId: number; expected_version: number }) => {
      const res = await apiClient.post<ApiEnvelope<WorkerAppeal>>(
        `/workers/me/appeals/${args.appealId}/withdraw`,
        { expected_version: args.expected_version },
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["worker", "appeals"] });
    },
  });
}

export function useHandlerAppealsQuery(statusFilter?: string, subjectType?: string) {
  return useQuery<HandlerAppeal[]>({
    queryKey: ["appeals", "queue", { statusFilter, subjectType }],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<HandlerAppeal[]>>("/appeals", {
        params: {
          status_filter: statusFilter || undefined,
          subject_type: subjectType || undefined,
        },
      });
      return unwrapEnvelope(res.data);
    },
  });
}

export function useStartAppealReviewMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { appealId: number; expected_version: number; note?: string }) => {
      const res = await apiClient.post<ApiEnvelope<HandlerAppeal>>(
        `/appeals/${args.appealId}/start-review`,
        { expected_version: args.expected_version, note: args.note || null },
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["appeals", "queue"] });
    },
  });
}

export function useAddAppealInternalNoteMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { appealId: number; expected_version: number; note: string }) => {
      const res = await apiClient.post<ApiEnvelope<HandlerAppeal>>(
        `/appeals/${args.appealId}/internal-note`,
        { expected_version: args.expected_version, note: args.note },
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["appeals", "queue"] });
    },
  });
}

export function useRespondAppealMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      appealId: number;
      expected_version: number;
      response_text: string;
      internal_note?: string | null;
      close_immediately?: boolean;
    }) => {
      const res = await apiClient.post<ApiEnvelope<HandlerAppeal>>(
        `/appeals/${args.appealId}/respond`,
        {
          expected_version: args.expected_version,
          response_text: args.response_text,
          internal_note: args.internal_note || null,
          close_immediately: Boolean(args.close_immediately),
        },
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["appeals", "queue"] });
    },
  });
}

export function useCloseAppealMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      appealId: number;
      expected_version: number;
      internal_note?: string | null;
    }) => {
      const res = await apiClient.post<ApiEnvelope<HandlerAppeal>>(
        `/appeals/${args.appealId}/close`,
        { expected_version: args.expected_version, internal_note: args.internal_note || null },
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["appeals", "queue"] });
    },
  });
}
