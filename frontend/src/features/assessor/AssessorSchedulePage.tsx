import { Calendar, Clock } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  useAssessorAvailabilityQuery,
  useAssessorCandidateDetailQuery,
  useAssessorCandidatesQuery,
  useAssessorScheduleMutation,
} from "./api";

export function AssessorSchedulePage() {
  const { t } = useTranslation();
  const [searchParams] = useSearchParams();
  const pushToast = useToastStore((s) => s.pushToast);

  const initialId = Number(searchParams.get("assignmentId") ?? "0");
  const [selectedId, setSelectedId] = useState<number>(initialId);

  const candidatesQuery = useAssessorCandidatesQuery({ page: 1, page_size: 50 });
  const availabilityQuery = useAssessorAvailabilityQuery();
  const detailQuery = useAssessorCandidateDetailQuery(selectedId);
  const scheduleMut = useAssessorScheduleMutation();

  const [scheduledAt, setScheduledAt] = useState("");
  const [durationMinutes, setDurationMinutes] = useState("60");
  const [mode, setMode] = useState<"ONLINE" | "OFFLINE" | "HYBRID">("OFFLINE");
  const [venue, setVenue] = useState("");
  const [instructions, setInstructions] = useState("");
  const [reason, setReason] = useState("");

  useEffect(() => {
    if (selectedId === 0 && candidatesQuery.data?.items.length) {
      setSelectedId(candidatesQuery.data.items[0].assignment_id);
    }
  }, [selectedId, candidatesQuery.data]);

  useEffect(() => {
    const a = detailQuery.data?.assignment;
    if (!a) return;
    setMode(a.mode);
    setDurationMinutes(String(a.duration_minutes));
    setVenue(a.venue ?? "");
    setInstructions(a.instructions ?? "");
    if (a.scheduled_at) {
      const local = new Date(a.scheduled_at);
      if (!Number.isNaN(local.getTime())) {
        const tzOffsetMs = local.getTimezoneOffset() * 60000;
        setScheduledAt(new Date(local.getTime() - tzOffsetMs).toISOString().slice(0, 16));
      }
    }
  }, [detailQuery.data]);

  if (candidatesQuery.isLoading || availabilityQuery.isLoading) {
    return <LoadingState />;
  }
  if (candidatesQuery.error) {
    const mapped = mapApiError(candidatesQuery.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void candidatesQuery.refetch()}
      />
    );
  }

  const candidates = (candidatesQuery.data?.items ?? []).filter(
    (c) => !["APPROVED", "REJECTED", "CANCELLED"].includes(c.status),
  );
  const slots = availabilityQuery.data ?? [];
  const activeAssignment = detailQuery.data?.assignment;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedId || !scheduledAt || !activeAssignment) return;
    try {
      await scheduleMut.mutateAsync({
        assignmentId: selectedId,
        scheduled_at: new Date(scheduledAt).toISOString(),
        duration_minutes: Number(durationMinutes) || 60,
        mode,
        venue: venue.trim() || undefined,
        instructions: instructions.trim() || undefined,
        reason: reason.trim() || undefined,
        version: activeAssignment.version,
      });
      pushToast({
        variant: "success",
        title: t("assessor.schedule.title"),
        message: t("assessor.schedule.savedMsg"),
      });
      setReason("");
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <Calendar className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("assessor.schedule.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("assessor.schedule.subtitle")}</p>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
          <Clock className="h-5 w-5 text-brand-600" aria-hidden="true" />
          <span>{t("assessor.schedule.availabilityTitle")}</span>
        </h2>
        {slots.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">{t("assessor.schedule.noAvailability")}</p>
        ) : (
          <ul className="mt-3 flex flex-wrap gap-2 text-xs">
            {slots.map((slot) => (
              <li
                key={slot.id}
                className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 font-medium text-slate-800"
              >
                {new Date(slot.start_at).toLocaleString()} –{" "}
                {new Date(slot.end_at).toLocaleString()}
              </li>
            ))}
          </ul>
        )}
      </section>

      {candidates.length === 0 ? (
        <EmptyState description={t("assessor.schedule.noOpenAssignments")} />
      ) : (
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
        >
          <div className="flex flex-wrap items-end justify-between gap-3">
            <label className="block flex-1">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                {t("assessor.schedule.selectCandidate")}
              </span>
              <select
                value={selectedId || ""}
                onChange={(e) => setSelectedId(Number(e.target.value))}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                {candidates.map((c) => (
                  <option key={c.assignment_id} value={c.assignment_id}>
                    #{c.assignment_id} — {c.worker_name} ({c.qualification_code}) [{c.status}]
                  </option>
                ))}
              </select>
            </label>
            {activeAssignment && <StatusChip label={activeAssignment.status} tone="info" />}
          </div>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <label className="block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                {t("assessor.schedule.dateTimeLabel")}
              </span>
              <input
                type="datetime-local"
                required
                value={scheduledAt}
                onChange={(e) => setScheduledAt(e.target.value)}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </label>

            <label className="block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                {t("assessor.schedule.durationLabel")}
              </span>
              <input
                type="number"
                min={15}
                max={480}
                required
                value={durationMinutes}
                onChange={(e) => setDurationMinutes(e.target.value)}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </label>

            <label className="block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                {t("assessor.schedule.modeLabel")}
              </span>
              <select
                value={mode}
                onChange={(e) => setMode(e.target.value as "ONLINE" | "OFFLINE" | "HYBRID")}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                <option value="OFFLINE">OFFLINE</option>
                <option value="ONLINE">ONLINE</option>
                <option value="HYBRID">HYBRID</option>
              </select>
            </label>
          </div>

          <label className="block">
            <span className="mb-1 block text-xs font-semibold text-slate-700">
              {t("assessor.schedule.venueLabel")}
            </span>
            <input
              type="text"
              value={venue}
              onChange={(e) => setVenue(e.target.value)}
              placeholder={t("assessor.schedule.venuePlaceholder")}
              className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
            />
          </label>

          <label className="block">
            <span className="mb-1 block text-xs font-semibold text-slate-700">
              {t("assessor.schedule.instructionsLabel")}
            </span>
            <textarea
              rows={3}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder={t("assessor.schedule.instructionsPlaceholder")}
              className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
            />
          </label>

          <label className="block">
            <span className="mb-1 block text-xs font-semibold text-slate-700">
              {t("assessor.schedule.reasonLabel")}
            </span>
            <input
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={t("assessor.schedule.reasonPlaceholder")}
              className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
            />
          </label>

          <Button type="submit" variant="primary" disabled={scheduleMut.isPending}>
            {t("assessor.schedule.saveBtn")}
          </Button>
        </form>
      )}
    </div>
  );
}
