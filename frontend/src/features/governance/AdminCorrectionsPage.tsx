import { Check, GitPullRequest, ShieldAlert, X } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { useAuthStore } from "../auth/store";
import {
  useApplyCorrectionMutation,
  useCorrectionRequestsQuery,
  useCreateCorrectionMutation,
  useDecideCorrectionMutation,
  useWithdrawCorrectionMutation,
} from "./api";

export function AdminCorrectionsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const user = useAuthStore((s) => s.user);

  const [statusFilter, setStatusFilter] = useState("");
  const [subjectFilter, setSubjectFilter] = useState("");
  const [decisionNotes, setDecisionNotes] = useState<Record<number, string>>({});

  // Support/Result request creation form
  const [newSubjectType, setNewSubjectType] = useState<
    "RESULT" | "EVIDENCE_VERIFICATION" | "OTHER_VERIFIED_RECORD"
  >(user?.role === "ADMIN" ? "EVIDENCE_VERIFICATION" : "RESULT");
  const [newSubjectId, setNewSubjectId] = useState("");
  const [newAssignmentId, setNewAssignmentId] = useState("");
  const [newScore, setNewScore] = useState("");
  const [newOutcome, setNewOutcome] = useState("");
  const [newReason, setNewReason] = useState("");

  const query = useCorrectionRequestsQuery({
    status: statusFilter || undefined,
    subject_type: subjectFilter || undefined,
  });
  const createMut = useCreateCorrectionMutation();
  const decideMut = useDecideCorrectionMutation();
  const applyMut = useApplyCorrectionMutation();
  const withdrawMut = useWithdrawCorrectionMutation();

  const onErr = (err: unknown) => {
    const mapped = mapApiError(err);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: mapped.backendMessage || mapped.message,
    });
  };

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const proposed: Record<string, unknown> =
        newSubjectType === "RESULT"
          ? {
              ...(newScore.trim() ? { new_score: Number(newScore) } : {}),
              ...(newOutcome.trim() ? { new_outcome: newOutcome.trim() } : {}),
            }
          : { support_note: newReason.trim() };
      await createMut.mutateAsync({
        subject_type: newSubjectType,
        subject_id: Number(newSubjectId),
        assignment_id: Number(newAssignmentId),
        reason: newReason.trim(),
        proposed_change: proposed,
      });
      setNewSubjectId("");
      setNewAssignmentId("");
      setNewScore("");
      setNewOutcome("");
      setNewReason("");
      pushToast({
        variant: "success",
        title: t("governance.corrections.title"),
        message: "Correction request submitted.",
      });
    } catch (err) {
      onErr(err);
    }
  };

  if (query.isLoading) return <LoadingState />;
  if (query.error || !query.data) {
    const mapped = query.error ? mapApiError(query.error) : null;
    return (
      <ErrorState
        message={mapped?.backendMessage || mapped?.message || t("common.errorTitle")}
        onRetry={() => void query.refetch()}
      />
    );
  }

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <GitPullRequest className="h-6 w-6 text-brand-600" aria-hidden="true" />
          {t("governance.corrections.title")}
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          {t("governance.corrections.subtitle")}
        </p>

        <div className="mt-3 rounded-xl border border-blue-200 bg-blue-50 p-3 text-xs text-blue-900">
          Separation of duties: Official <strong>RESULT</strong> corrections can be
          approved or rejected only by an independent{" "}
          <strong>AWARDING_REVIEWER</strong> without conflict of interest.{" "}
          <strong>ADMIN</strong> handles non-outcome support requests only. Corrections
          never mutate records silently and RESULT application is blocked once a{" "}
          <strong>FINAL</strong> awarding decision exists.
        </div>

        {(user?.role === "ADMIN" || user?.role === "ASSESSOR") && (
          <form
            onSubmit={(e) => void handleCreate(e)}
            className="mt-4 grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2 lg:grid-cols-6"
          >
            <select
              aria-label="Subject type"
              value={newSubjectType}
              onChange={(e) =>
                setNewSubjectType(
                  e.target.value as
                    | "RESULT"
                    | "EVIDENCE_VERIFICATION"
                    | "OTHER_VERIFIED_RECORD",
                )
              }
              className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
            >
              <option value="RESULT">RESULT</option>
              <option value="EVIDENCE_VERIFICATION">EVIDENCE_VERIFICATION</option>
              <option value="OTHER_VERIFIED_RECORD">OTHER_VERIFIED_RECORD</option>
            </select>
            <input
              type="number"
              required
              min={1}
              placeholder="Assignment ID"
              value={newAssignmentId}
              onChange={(e) => setNewAssignmentId(e.target.value)}
              className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
            />
            <input
              type="number"
              required
              min={1}
              placeholder="Subject ID"
              value={newSubjectId}
              onChange={(e) => setNewSubjectId(e.target.value)}
              className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
            />
            {newSubjectType === "RESULT" && (
              <>
                <input
                  type="text"
                  placeholder="Proposed score"
                  value={newScore}
                  onChange={(e) => setNewScore(e.target.value)}
                  className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
                />
                <input
                  type="text"
                  placeholder="Proposed outcome"
                  value={newOutcome}
                  onChange={(e) => setNewOutcome(e.target.value)}
                  className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
                />
              </>
            )}
            <input
              type="text"
              required
              minLength={3}
              placeholder="Reason (required)"
              value={newReason}
              onChange={(e) => setNewReason(e.target.value)}
              className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm sm:col-span-2"
            />
            <Button
              type="submit"
              disabled={createMut.isPending}
              className="min-h-[44px]"
            >
              Submit Request
            </Button>
          </form>
        )}

        <div className="mt-4 flex flex-wrap gap-3">
          <select
            aria-label="Filter status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          >
            <option value="">All statuses</option>
            <option value="PENDING">PENDING</option>
            <option value="APPROVED">APPROVED</option>
            <option value="REJECTED">REJECTED</option>
            <option value="APPLIED">APPLIED</option>
            <option value="WITHDRAWN">WITHDRAWN</option>
            <option value="EXPIRED">EXPIRED</option>
          </select>
          <select
            aria-label="Filter subject type"
            value={subjectFilter}
            onChange={(e) => setSubjectFilter(e.target.value)}
            className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm"
          >
            <option value="">All types</option>
            <option value="RESULT">RESULT</option>
            <option value="EVIDENCE_VERIFICATION">EVIDENCE_VERIFICATION</option>
            <option value="OTHER_VERIFIED_RECORD">OTHER_VERIFIED_RECORD</option>
          </select>
        </div>
      </section>

      {query.data.length === 0 ? (
        <EmptyState
          title="No correction requests"
          description="No requests match your role or filters."
        />
      ) : (
        <div className="space-y-4">
          {query.data.map((req) => {
            const canDecideResult =
              req.subject_type === "RESULT" && user?.role === "AWARDING_REVIEWER";
            const canDecideSupport =
              req.subject_type !== "RESULT" && user?.role === "ADMIN";
            const canDecide =
              req.status === "PENDING" &&
              user?.id !== req.requested_by &&
              (canDecideResult || canDecideSupport);

            return (
              <article
                key={req.id}
                className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-sm font-bold text-slate-900">
                      #{req.id} · {req.subject_type} (subject #{req.subject_id}, assn #
                      {req.assignment_id})
                    </span>
                    <StatusChip
                      label={req.status}
                      tone={
                        req.status === "APPLIED" || req.status === "APPROVED"
                          ? "success"
                          : req.status === "REJECTED" || req.status === "EXPIRED"
                            ? "warning"
                            : "info"
                      }
                    />
                    {req.blocked_by_final_decision && (
                      <StatusChip label="FINAL decision blocks apply" tone="warning" />
                    )}
                  </div>
                  <span className="text-xs text-slate-500">
                    v{req.version} · expires {new Date(req.expires_at).toLocaleDateString()}
                  </span>
                </div>

                <p className="mt-2 text-sm text-slate-800">
                  <strong>Reason:</strong> {req.reason}
                </p>

                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                    <div className="text-xs font-bold uppercase text-slate-500">
                      Original Frozen Snapshot
                    </div>
                    <pre className="mt-1 overflow-x-auto text-xs text-slate-800">
                      {JSON.stringify(req.original_snapshot, null, 2)}
                    </pre>
                  </div>
                  <div className="rounded-xl border border-brand-200 bg-brand-50/40 p-3">
                    <div className="text-xs font-bold uppercase text-brand-800">
                      Proposed Change
                    </div>
                    <pre className="mt-1 overflow-x-auto text-xs text-slate-800">
                      {JSON.stringify(req.proposed_change, null, 2)}
                    </pre>
                  </div>
                </div>

                {req.applied_ref && (
                  <p className="mt-2 font-mono text-xs text-emerald-800">
                    Applied link: {JSON.stringify(req.applied_ref)}
                  </p>
                )}

                {req.status === "PENDING" && !canDecide && user?.role !== "ASSESSOR" && (
                  <p className="mt-2 flex items-center gap-1.5 text-xs text-amber-800">
                    <ShieldAlert className="h-4 w-4" aria-hidden="true" />
                    {req.subject_type === "RESULT" && user?.role === "ADMIN"
                      ? "Admins cannot decide official RESULT corrections (AWARDING_REVIEWER only)."
                      : user?.id === req.requested_by
                        ? "You requested this change and cannot decide it."
                        : "Eligible reviewer decision required."}
                  </p>
                )}

                <div className="mt-4 flex flex-wrap items-center gap-2">
                  {canDecide && (
                    <>
                      <input
                        type="text"
                        placeholder="Decision note (required to reject)"
                        value={decisionNotes[req.id] ?? ""}
                        onChange={(e) =>
                          setDecisionNotes((prev) => ({
                            ...prev,
                            [req.id]: e.target.value,
                          }))
                        }
                        className="min-h-[44px] flex-1 rounded-lg border border-slate-300 px-3 text-sm"
                      />
                      <Button
                        onClick={async () => {
                          try {
                            await decideMut.mutateAsync({
                              id: req.id,
                              decision: "APPROVED",
                              decision_note: decisionNotes[req.id],
                              version: req.version,
                            });
                          } catch (err) {
                            onErr(err);
                          }
                        }}
                        className="min-h-[44px]"
                      >
                        <Check className="h-4 w-4" aria-hidden="true" />
                        Approve
                      </Button>
                      <Button
                        variant="secondary"
                        onClick={async () => {
                          try {
                            await decideMut.mutateAsync({
                              id: req.id,
                              decision: "REJECTED",
                              decision_note: decisionNotes[req.id],
                              version: req.version,
                            });
                          } catch (err) {
                            onErr(err);
                          }
                        }}
                        className="min-h-[44px]"
                      >
                        <X className="h-4 w-4" aria-hidden="true" />
                        Reject
                      </Button>
                    </>
                  )}

                  {req.status === "APPROVED" &&
                    req.apply_supported &&
                    !req.blocked_by_final_decision && (
                      <Button
                        onClick={async () => {
                          try {
                            await applyMut.mutateAsync({
                              id: req.id,
                              version: req.version,
                            });
                          } catch (err) {
                            onErr(err);
                          }
                        }}
                        className="min-h-[44px]"
                      >
                        Apply Approved Correction
                      </Button>
                    )}

                  {req.status === "APPROVED" && !req.apply_supported && (
                    <span className="text-xs font-medium text-slate-600">
                      Automatic apply not yet supported for {req.subject_type} (recorded
                      as APPROVED, applied_at=null).
                    </span>
                  )}

                  {req.status === "PENDING" &&
                    (user?.id === req.requested_by || user?.role === "ADMIN") && (
                      <Button
                        variant="secondary"
                        onClick={async () => {
                          try {
                            await withdrawMut.mutateAsync(req.id);
                          } catch (err) {
                            onErr(err);
                          }
                        }}
                        className="min-h-[44px]"
                      >
                        Withdraw
                      </Button>
                    )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
