import { AlertTriangle, Calendar, ClipboardCheck, UserPlus, XCircle } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  AssessmentAssignment,
  AssessmentMode,
  useAdminAssessmentsQuery,
  useAdminAssessorsQuery,
  useAdminUsersQuery,
  useAssignAssessorMutation,
  useAssessorSuggestionsQuery,
  useCancelAssessmentMutation,
  useCreateAssessmentMutation,
  useScheduleAssessmentMutation,
} from "./api";

export function AdminAssessmentsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [statusFilter, setStatusFilter] = useState("");
  const [selectedWorkerId, setSelectedWorkerId] = useState("");
  const [createMode, setCreateMode] = useState<AssessmentMode>("OFFLINE");
  const [actionError, setActionError] = useState<string | null>(null);

  const [assignTargetId, setAssignTargetId] = useState<Record<number, string>>({});
  const [openSuggestionsFor, setOpenSuggestionsFor] = useState<number | null>(null);
  const [schedTarget, setSchedTarget] = useState<AssessmentAssignment | null>(null);
  const [schedWhen, setSchedWhen] = useState("");
  const [schedDuration, setSchedDuration] = useState(60);
  const [schedMode, setSchedMode] = useState<AssessmentMode>("OFFLINE");
  const [schedVenue, setSchedVenue] = useState("");

  const [cancelTarget, setCancelTarget] = useState<AssessmentAssignment | null>(null);
  const [cancelReason, setCancelReason] = useState("");

  const assessmentsQuery = useAdminAssessmentsQuery(statusFilter || undefined);
  const assessorsQuery = useAdminAssessorsQuery();
  const workersQuery = useAdminUsersQuery({ role: "WORKER" });
  const suggestionsQuery = useAssessorSuggestionsQuery(openSuggestionsFor);

  const createMut = useCreateAssessmentMutation();
  const assignMut = useAssignAssessorMutation();
  const scheduleMut = useScheduleAssessmentMutation();
  const cancelMut = useCancelAssessmentMutation();

  const reportError = (err: unknown) => {
    const mapped = mapApiError(err);
    const msg = mapped.backendMessage || mapped.message;
    setActionError(msg);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: msg,
      traceId: mapped.traceId,
      code: mapped.code,
      status: mapped.status,
    });
  };

  if (
    assessmentsQuery.isLoading ||
    assessorsQuery.isLoading ||
    workersQuery.isLoading
  ) {
    return <LoadingState />;
  }
  if (assessmentsQuery.error) {
    return (
      <ErrorState
        message={mapApiError(assessmentsQuery.error).message}
        onRetry={() => void assessmentsQuery.refetch()}
      />
    );
  }

  const assignments = assessmentsQuery.data ?? [];
  const assessors = assessorsQuery.data ?? [];
  const candidateWorkers = (workersQuery.data ?? []).filter(
    (w) =>
      w.worker_profile_id !== null &&
      (w.qualification_choice_status === "CHOSEN" ||
        w.qualification_choice_status === "REVIEW_REQUESTED"),
  );

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedWorkerId) return;
    setActionError(null);
    try {
      await createMut.mutateAsync({
        worker_id: Number(selectedWorkerId),
        mode: createMode,
      });
      pushToast({
        variant: "success",
        title: t("admin.assessments.title"),
        message: t("admin.assessments.createdMsg"),
      });
      setSelectedWorkerId("");
    } catch (err) {
      reportError(err);
    }
  };

  const handleAssign = async (item: AssessmentAssignment) => {
    const assessorId = Number(assignTargetId[item.id]);
    if (!assessorId) return;
    setActionError(null);
    try {
      await assignMut.mutateAsync({
        assignmentId: item.id,
        assessor_id: assessorId,
        version: item.version,
      });
      pushToast({
        variant: "success",
        title: `#${item.id}`,
        message: t("admin.assessments.assignedMsg"),
      });
    } catch (err) {
      reportError(err);
    }
  };

  const handleSchedule = async (e: FormEvent) => {
    e.preventDefault();
    if (!schedTarget || !schedWhen) return;
    setActionError(null);
    try {
      await scheduleMut.mutateAsync({
        assignmentId: schedTarget.id,
        scheduled_at: new Date(schedWhen).toISOString(),
        duration_minutes: schedDuration,
        mode: schedMode,
        venue: schedVenue.trim() || undefined,
        version: schedTarget.version,
      });
      pushToast({
        variant: "success",
        title: `#${schedTarget.id}`,
        message: t("admin.assessments.scheduledMsg"),
      });
      setSchedTarget(null);
    } catch (err) {
      reportError(err);
    }
  };

  const handleCancel = async (e: FormEvent) => {
    e.preventDefault();
    if (!cancelTarget || cancelReason.trim().length < 3) return;
    setActionError(null);
    try {
      await cancelMut.mutateAsync({
        assignmentId: cancelTarget.id,
        reason: cancelReason.trim(),
        version: cancelTarget.version,
      });
      pushToast({
        variant: "success",
        title: `#${cancelTarget.id}`,
        message: t("admin.assessments.cancelledMsg"),
      });
      setCancelTarget(null);
      setCancelReason("");
    } catch (err) {
      reportError(err);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <ClipboardCheck className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("admin.assessments.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("admin.assessments.subtitle")}</p>
          </div>
          <select
            aria-label={t("admin.assessments.filterStatus")}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          >
            <option value="">{t("admin.assessments.allStatuses")}</option>
            <option value="PROFILE_SUBMITTED">PROFILE_SUBMITTED</option>
            <option value="ASSESSMENT_ASSIGNED">ASSESSMENT_ASSIGNED</option>
            <option value="SCHEDULED">SCHEDULED</option>
            <option value="CANCELLED">CANCELLED</option>
          </select>
        </div>

        {/* Create from Worker Qualification Choice */}
        <form
          onSubmit={(e) => void handleCreate(e)}
          className="mt-5 grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 md:grid-cols-3"
        >
          <select
            aria-label={t("admin.assessments.selectWorker")}
            required
            value={selectedWorkerId}
            onChange={(e) => setSelectedWorkerId(e.target.value)}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          >
            <option value="">{t("admin.assessments.selectWorkerPlaceholder")}</option>
            {candidateWorkers.map((w) => (
              <option key={w.id} value={String(w.worker_profile_id)}>
                {w.name} — {w.qualification_choice_code} ({w.qualification_choice_status})
              </option>
            ))}
          </select>
          <select
            aria-label={t("admin.assessments.modeLabel")}
            value={createMode}
            onChange={(e) => setCreateMode(e.target.value as AssessmentMode)}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          >
            <option value="OFFLINE">OFFLINE</option>
            <option value="ONLINE">ONLINE</option>
            <option value="HYBRID">HYBRID</option>
          </select>
          <Button type="submit" variant="primary" disabled={!selectedWorkerId || createMut.isPending}>
            {t("admin.assessments.createBtn")}
          </Button>
        </form>

        {actionError && (
          <div
            role="alert"
            className="mt-4 flex items-center gap-2 rounded-xl border border-rose-300 bg-rose-50 p-3 text-sm font-medium text-rose-900"
          >
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{actionError}</span>
          </div>
        )}
      </section>

      {/* Schedule / Reschedule Form */}
      {schedTarget && (
        <form
          onSubmit={(e) => void handleSchedule(e)}
          className="rounded-2xl border border-brand-300 bg-brand-50/40 p-5 shadow-sm"
        >
          <h2 className="text-base font-bold text-slate-900">
            {t("admin.assessments.scheduleTitle", { id: schedTarget.id })}
          </h2>
          <div className="mt-3 grid gap-3 md:grid-cols-4">
            <input
              type="datetime-local"
              required
              aria-label={t("admin.assessments.scheduledAt")}
              value={schedWhen}
              onChange={(e) => setSchedWhen(e.target.value)}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            />
            <input
              type="number"
              min={15}
              max={480}
              aria-label={t("admin.assessments.durationLabel")}
              value={schedDuration}
              onChange={(e) => setSchedDuration(Number(e.target.value))}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            />
            <select
              aria-label={t("admin.assessments.modeLabel")}
              value={schedMode}
              onChange={(e) => setSchedMode(e.target.value as AssessmentMode)}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            >
              <option value="OFFLINE">OFFLINE</option>
              <option value="ONLINE">ONLINE</option>
              <option value="HYBRID">HYBRID</option>
            </select>
            <input
              type="text"
              aria-label={t("admin.assessments.venueLabel")}
              value={schedVenue}
              onChange={(e) => setSchedVenue(e.target.value)}
              placeholder={t("admin.assessments.venuePlaceholder")}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
            />
          </div>
          <div className="mt-3 flex gap-2">
            <Button type="submit" variant="primary" disabled={scheduleMut.isPending}>
              {t("admin.assessments.saveScheduleBtn")}
            </Button>
            <Button type="button" variant="secondary" onClick={() => setSchedTarget(null)}>
              {t("admin.qualifications.cancel")}
            </Button>
          </div>
        </form>
      )}

      {/* Cancel Confirmation */}
      {cancelTarget && (
        <form
          onSubmit={(e) => void handleCancel(e)}
          className="rounded-2xl border border-rose-300 bg-rose-50 p-5"
        >
          <h2 className="text-base font-bold text-rose-950">
            {t("admin.assessments.cancelTitle", { id: cancelTarget.id })}
          </h2>
          <input
            type="text"
            required
            minLength={3}
            aria-label={t("admin.assessments.cancelReasonLabel")}
            value={cancelReason}
            onChange={(e) => setCancelReason(e.target.value)}
            placeholder={t("admin.assessments.cancelReasonPlaceholder")}
            className="mt-3 min-h-[44px] w-full rounded-xl border border-rose-300 bg-white px-3 text-sm"
          />
          <div className="mt-3 flex gap-2">
            <Button type="submit" variant="danger" disabled={cancelMut.isPending}>
              {t("admin.assessments.confirmCancelBtn")}
            </Button>
            <Button type="button" variant="secondary" onClick={() => setCancelTarget(null)}>
              {t("admin.qualifications.cancel")}
            </Button>
          </div>
        </form>
      )}

      {assignments.length === 0 ? (
        <EmptyState description={t("admin.assessments.empty")} />
      ) : (
        <div className="space-y-4">
          {assignments.map((item) => (
            <article
              key={item.id}
              className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-slate-600">#{item.id}</span>
                    <StatusChip
                      label={item.status}
                      tone={
                        item.status === "SCHEDULED"
                          ? "success"
                          : item.status === "CANCELLED"
                            ? "danger"
                            : "warning"
                      }
                    />
                    <StatusChip label={item.mode} tone="info" />
                    {item.is_illustrative && (
                      <StatusChip label="ILLUSTRATIVE" tone="warning" />
                    )}
                  </div>
                  <h2 className="mt-2 text-lg font-bold text-slate-900">
                    {item.worker_name} — {item.qualification_code} (v{item.qualification_version})
                  </h2>
                  <p className="mt-1 text-xs text-slate-600">
                    {item.qualification_title} • {t("admin.assessments.assessorLabel")}:{" "}
                    <strong>{item.assessor_name ?? t("admin.assessments.unassigned")}</strong>
                    {item.scheduled_at &&
                      ` • ${new Date(item.scheduled_at).toLocaleString()} (${item.duration_minutes}m)`}
                    {item.venue && ` • ${item.venue}`}
                  </p>
                  {item.warning && (
                    <p className="mt-1 text-xs font-medium text-amber-800">{item.warning}</p>
                  )}
                </div>

                {item.status !== "CANCELLED" &&
                  item.status !== "APPROVED" &&
                  item.status !== "REJECTED" && (
                    <div className="flex flex-wrap items-center gap-2">
                      <select
                        aria-label={`Assign assessor for #${item.id}`}
                        value={assignTargetId[item.id] ?? ""}
                        onChange={(e) =>
                          setAssignTargetId((prev) => ({
                            ...prev,
                            [item.id]: e.target.value,
                          }))
                        }
                        className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-2.5 text-xs"
                      >
                        <option value="">{t("admin.assessments.pickAssessor")}</option>
                        {assessors.map((a) => (
                          <option key={a.id} value={String(a.id)}>
                            {a.user_name} ({a.trade_specialisations.join(", ")})
                          </option>
                        ))}
                      </select>
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={!assignTargetId[item.id] || assignMut.isPending}
                        onClick={() => void handleAssign(item)}
                        className="min-h-[40px] px-3 py-1.5 text-xs"
                      >
                        <UserPlus className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t("admin.assessments.assignBtn")}</span>
                      </Button>

                      <Button
                        type="button"
                        variant="ghost"
                        data-testid={`suggestions-toggle-${item.id}`}
                        aria-expanded={openSuggestionsFor === item.id}
                        onClick={() =>
                          setOpenSuggestionsFor((prev) => (prev === item.id ? null : item.id))
                        }
                        className="min-h-[44px] border border-slate-300 px-3 py-1.5 text-xs"
                      >
                        <span>
                          {openSuggestionsFor === item.id
                            ? t("admin.assessments.hideSuggestionsBtn")
                            : t("admin.assessments.suggestionsBtn")}
                        </span>
                      </Button>

                      {(item.status === "ASSESSMENT_ASSIGNED" ||
                        item.status === "SCHEDULED") && (
                        <Button
                          type="button"
                          variant="primary"
                          onClick={() => {
                            setSchedTarget(item);
                            setSchedMode(item.mode);
                            setSchedDuration(item.duration_minutes);
                            setSchedVenue(item.venue ?? "");
                          }}
                          className="min-h-[40px] px-3 py-1.5 text-xs"
                        >
                          <Calendar className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>
                            {item.status === "SCHEDULED"
                              ? t("admin.assessments.rescheduleBtn")
                              : t("admin.assessments.scheduleBtn")}
                          </span>
                        </Button>
                      )}

                      <Button
                        type="button"
                        variant="danger"
                        onClick={() => setCancelTarget(item)}
                        className="min-h-[40px] px-3 py-1.5 text-xs"
                      >
                        <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{t("admin.assessments.cancelBtn")}</span>
                      </Button>
                    </div>
                  )}
              </div>

              <div className="mt-4 flex flex-wrap gap-2 text-xs text-slate-600">
                <span className="font-semibold text-slate-800">
                  {t("admin.assessments.tasksCount", { count: item.tasks.length })}:
                </span>
                {item.tasks.map((task) => (
                  <span key={task.id} className="rounded-lg bg-slate-100 px-2 py-0.5">
                    {task.nos_code}
                  </span>
                ))}
              </div>

              {openSuggestionsFor === item.id && (
                <section
                  data-testid={`assessor-suggestions-panel-${item.id}`}
                  aria-label={t("admin.assessments.suggestionsTitle")}
                  className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-800"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="text-sm font-semibold text-slate-900">
                      {t("admin.assessments.suggestionsTitle")}
                    </h4>
                  </div>
                  {suggestionsQuery.isLoading ? (
                    <p className="mt-2 text-slate-600">
                      {t("admin.assessments.suggestionsLoading")}
                    </p>
                  ) : suggestionsQuery.error ? (
                    <p className="mt-2 text-rose-700" role="alert">
                      {mapApiError(suggestionsQuery.error).message}
                    </p>
                  ) : suggestionsQuery.data ? (
                    <div className="mt-2 space-y-3">
                      <p className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-slate-700">
                        {suggestionsQuery.data.advisory_notice}
                      </p>

                      <div>
                        <h5 className="font-semibold text-slate-900">
                          {t("admin.assessments.eligibleHeading", {
                            count: suggestionsQuery.data.eligible.length,
                          })}
                        </h5>
                        {suggestionsQuery.data.eligible.length === 0 ? (
                          <p className="mt-1 text-slate-600">
                            {t("admin.assessments.noEligible")}
                          </p>
                        ) : (
                          <ul className="mt-2 space-y-2">
                            {suggestionsQuery.data.eligible.map((cand) => {
                              const isPicked = assignTargetId[item.id] === String(cand.assessor_id);
                              return (
                                <li
                                  key={cand.assessor_id}
                                  data-testid={`suggested-assessor-${cand.assessor_id}`}
                                  className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-slate-200 bg-white p-3"
                                >
                                  <div className="space-y-1">
                                    <div className="flex flex-wrap items-center gap-2">
                                      <span className="font-semibold text-slate-900">
                                        {cand.assessor_name}
                                      </span>
                                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-800">
                                        {t("admin.assessments.openWorkloadLabel", {
                                          count: cand.open_assignments_count,
                                        })}
                                      </span>
                                      {cand.location_match && (
                                        <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-900">
                                          {t("admin.assessments.regionMatchTag")}
                                        </span>
                                      )}
                                    </div>
                                    <p className="text-slate-600">{cand.credential_summary}</p>
                                    <ul className="list-disc space-y-0.5 pl-4 text-slate-700">
                                      {cand.reasons.map((r) => (
                                        <li key={r}>{r}</li>
                                      ))}
                                    </ul>
                                  </div>
                                  <Button
                                    type="button"
                                    variant={isPicked ? "primary" : "secondary"}
                                    data-testid={`select-suggested-assessor-${cand.assessor_id}`}
                                    onClick={() =>
                                      setAssignTargetId((prev) => ({
                                        ...prev,
                                        [item.id]: String(cand.assessor_id),
                                      }))
                                    }
                                    className="min-h-[44px] px-3 py-1.5 text-xs"
                                  >
                                    {isPicked
                                      ? t("admin.assessments.selectedCandidateBtn")
                                      : t("admin.assessments.selectCandidateBtn")}
                                  </Button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </div>

                      {suggestionsQuery.data.excluded.length > 0 && (
                        <details className="rounded-lg border border-slate-200 bg-white px-3 py-2">
                          <summary className="cursor-pointer font-semibold text-slate-800">
                            {t("admin.assessments.excludedHeading", {
                              count: suggestionsQuery.data.excluded.length,
                            })}
                          </summary>
                          <ul className="mt-2 space-y-1.5 pl-4 text-slate-700">
                            {suggestionsQuery.data.excluded.map((ex) => (
                              <li key={ex.assessor_id} className="list-disc">
                                <span className="font-semibold">{ex.assessor_name}:</span>{" "}
                                {ex.reasons.join("; ")}
                              </li>
                            ))}
                          </ul>
                        </details>
                      )}
                    </div>
                  ) : null}
                </section>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
