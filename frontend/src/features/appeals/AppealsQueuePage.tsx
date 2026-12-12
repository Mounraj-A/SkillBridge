import { MessageSquareWarning, Send, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { useAuthStore } from "../auth/store";
import {
  HandlerAppeal,
  useAddAppealInternalNoteMutation,
  useCloseAppealMutation,
  useHandlerAppealsQuery,
  useRespondAppealMutation,
  useStartAppealReviewMutation,
} from "./api";

export function AppealsQueuePage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);
  const user = useAuthStore((s) => s.user);
  const canFormalRespond = user?.role === "ADMIN" || user?.role === "AWARDING_REVIEWER";

  const [statusFilter, setStatusFilter] = useState("");
  const [subjectFilter, setSubjectFilter] = useState("");
  const [activeId, setActiveId] = useState<number | null>(null);
  const [noteInput, setNoteInput] = useState("");
  const [responseInput, setResponseInput] = useState("");
  const [closeAfterReply, setCloseAfterReply] = useState(true);

  const queueQuery = useHandlerAppealsQuery(
    statusFilter || undefined,
    subjectFilter || undefined,
  );
  const startReview = useStartAppealReviewMutation();
  const addNote = useAddAppealInternalNoteMutation();
  const respondAppeal = useRespondAppealMutation();
  const closeAppeal = useCloseAppealMutation();

  if (queueQuery.isLoading) return <LoadingState />;
  if (queueQuery.error || !queueQuery.data) {
    const mapped = queueQuery.error ? mapApiError(queueQuery.error) : null;
    return (
      <ErrorState
        message={mapped?.backendMessage || mapped?.message || t("common.errorTitle")}
        onRetry={() => void queueQuery.refetch()}
      />
    );
  }

  const appeals = queueQuery.data;

  const handleAction = async (
    ap: HandlerAppeal,
    action: "start" | "note" | "respond" | "close",
  ) => {
    try {
      if (action === "start") {
        await startReview.mutateAsync({ appealId: ap.id, expected_version: ap.version });
      } else if (action === "note") {
        await addNote.mutateAsync({
          appealId: ap.id,
          expected_version: ap.version,
          note: noteInput.trim(),
        });
        setNoteInput("");
      } else if (action === "respond") {
        await respondAppeal.mutateAsync({
          appealId: ap.id,
          expected_version: ap.version,
          response_text: responseInput.trim(),
          internal_note: noteInput.trim() || null,
          close_immediately: closeAfterReply,
        });
        setResponseInput("");
        setNoteInput("");
      } else {
        await closeAppeal.mutateAsync({
          appealId: ap.id,
          expected_version: ap.version,
          internal_note: noteInput.trim() || null,
        });
        setNoteInput("");
      }
      pushToast({
        variant: "success",
        title: t("common.saved"),
        message: t("appeals.handler.actionSaved"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <MessageSquareWarning className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("appeals.handler.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("appeals.handler.subtitle")}</p>

        <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-950">
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <p>{t("appeals.common.disclaimer")}</p>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap gap-3">
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label={t("appeals.handler.filterStatus")}
            className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs"
          >
            <option value="">{t("appeals.handler.allStatuses")}</option>
            <option value="OPEN">OPEN</option>
            <option value="UNDER_REVIEW">UNDER_REVIEW</option>
            <option value="RESPONDED">RESPONDED</option>
            <option value="CLOSED">CLOSED</option>
          </select>
          <select
            value={subjectFilter}
            onChange={(e) => setSubjectFilter(e.target.value)}
            aria-label={t("appeals.handler.filterSubject")}
            className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs"
          >
            <option value="">{t("appeals.handler.allSubjects")}</option>
            <option value="REPORT_DECISION">REPORT_DECISION</option>
            <option value="GAP_RESULT">GAP_RESULT</option>
            <option value="TRAINING_PLAN">TRAINING_PLAN</option>
            <option value="OTHER">OTHER</option>
          </select>
        </div>
      </section>

      {appeals.length === 0 ? (
        <EmptyState description={t("appeals.handler.empty")} />
      ) : (
        <div className="space-y-4">
          {appeals.map((ap) => {
            const expanded = activeId === ap.id;
            const terminal = ap.status === "CLOSED" || ap.status === "WITHDRAWN";
            return (
              <article
                key={ap.id}
                className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-slate-700">
                        #{ap.id} · {ap.qualification_code} · {ap.subject_type}
                      </span>
                      {ap.category && <StatusChip label={ap.category} tone="neutral" />}
                      <StatusChip
                        label={ap.status}
                        tone={ap.status === "OPEN" ? "warning" : "info"}
                      />
                    </div>
                    <h2 className="mt-1 text-base font-bold text-slate-900">
                      {ap.worker_display_name} — {ap.qualification_title}
                    </h2>
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => {
                      setActiveId(expanded ? null : ap.id);
                      setNoteInput("");
                      setResponseInput("");
                    }}
                  >
                    {expanded ? t("common.close") : t("appeals.handler.manageBtn")}
                  </Button>
                </div>

                <p className="mt-3 whitespace-pre-wrap rounded-xl bg-slate-50 p-3 text-sm text-slate-800">
                  {ap.reason}
                </p>

                {ap.internal_note && (
                  <div className="mt-2 rounded-xl border border-slate-200 bg-slate-100 p-3 text-xs text-slate-700">
                    <span className="font-bold">{t("appeals.handler.internalNoteHeading")}: </span>
                    <span className="whitespace-pre-wrap">{ap.internal_note}</span>
                  </div>
                )}

                {ap.response_text && (
                  <div className="mt-2 rounded-xl border border-emerald-200 bg-emerald-50/70 p-3 text-xs text-emerald-950">
                    <span className="font-bold">
                      {t("appeals.worker.officialResponseHeading")}:{" "}
                    </span>
                    <span className="whitespace-pre-wrap">{ap.response_text}</span>
                  </div>
                )}

                {expanded && !terminal && (
                  <div className="mt-4 space-y-4 border-t border-slate-200 pt-4">
                    {ap.status === "OPEN" && (
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={startReview.isPending}
                        onClick={() => void handleAction(ap, "start")}
                      >
                        {t("appeals.handler.startReviewBtn")}
                      </Button>
                    )}

                    <div>
                      <label
                        htmlFor={`int-note-${ap.id}`}
                        className="mb-1 block text-xs font-semibold text-slate-700"
                      >
                        {t("appeals.handler.addInternalNoteLabel")}
                      </label>
                      <div className="flex flex-wrap gap-2">
                        <input
                          id={`int-note-${ap.id}`}
                          type="text"
                          maxLength={2000}
                          value={noteInput}
                          onChange={(e) => setNoteInput(e.target.value)}
                          placeholder={t("appeals.handler.internalNotePlaceholder")}
                          className="min-h-[44px] flex-1 rounded-xl border border-slate-300 px-3 text-sm"
                        />
                        <Button
                          type="button"
                          variant="secondary"
                          disabled={noteInput.trim().length < 3 || addNote.isPending}
                          onClick={() => void handleAction(ap, "note")}
                        >
                          {t("appeals.handler.saveNoteBtn")}
                        </Button>
                      </div>
                    </div>

                    {canFormalRespond ? (
                      <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
                        <label
                          htmlFor={`resp-${ap.id}`}
                          className="block text-xs font-bold text-slate-900"
                        >
                          {t("appeals.handler.officialReplyLabel")}
                        </label>
                        <textarea
                          id={`resp-${ap.id}`}
                          rows={3}
                          maxLength={2000}
                          value={responseInput}
                          onChange={(e) => setResponseInput(e.target.value)}
                          placeholder={t("appeals.handler.officialReplyPlaceholder")}
                          className="w-full rounded-xl border border-slate-300 bg-white p-3 text-sm"
                        />
                        <label className="flex items-center gap-2 text-xs text-slate-700">
                          <input
                            type="checkbox"
                            checked={closeAfterReply}
                            onChange={(e) => setCloseAfterReply(e.target.checked)}
                          />
                          <span>{t("appeals.handler.closeImmediately")}</span>
                        </label>
                        <div className="flex flex-wrap gap-2">
                          <Button
                            type="button"
                            variant="primary"
                            disabled={responseInput.trim().length < 10 || respondAppeal.isPending}
                            onClick={() => void handleAction(ap, "respond")}
                          >
                            <Send className="h-4 w-4" aria-hidden="true" />
                            <span>{t("appeals.handler.sendResponseBtn")}</span>
                          </Button>
                          {ap.status === "RESPONDED" && (
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={closeAppeal.isPending}
                              onClick={() => void handleAction(ap, "close")}
                            >
                              {t("appeals.handler.closeBtn")}
                            </Button>
                          )}
                        </div>
                      </div>
                    ) : (
                      <p className="text-xs font-medium text-slate-600">
                        {t("appeals.handler.assessorNoteOnlyNotice")}
                      </p>
                    )}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
