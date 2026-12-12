import { Eye, FileText, RefreshCw, ShieldCheck } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  ChannelName,
  NotificationTemplate,
  useAdminDeliveriesQuery,
  useAdminPreviewTemplateMutation,
  useAdminRetryDeliveryMutation,
  useAdminTemplatesQuery,
  useAdminUpsertTemplateMutation,
} from "./api";

export function AdminNotificationsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [tab, setTab] = useState<"templates" | "deliveries">("templates");
  const [eventFilter, setEventFilter] = useState<string>("");
  const [selectedTpl, setSelectedTpl] = useState<NotificationTemplate | null>(null);
  const [editSubject, setEditSubject] = useState("");
  const [editBody, setEditBody] = useState("");
  const [needsNativeReview, setNeedsNativeReview] = useState(false);
  const [previewOut, setPreviewOut] = useState<{
    subject: string | null;
    body: string;
    warnings: string[];
  } | null>(null);

  const [statusFilter, setStatusFilter] = useState("");
  const [channelFilter, setChannelFilter] = useState("");

  const templatesQuery = useAdminTemplatesQuery(eventFilter || undefined);
  const deliveriesQuery = useAdminDeliveriesQuery(
    statusFilter || undefined,
    channelFilter || undefined,
  );
  const upsertTpl = useAdminUpsertTemplateMutation();
  const previewTpl = useAdminPreviewTemplateMutation();
  const retryDelivery = useAdminRetryDeliveryMutation();

  const selectForEdit = (tpl: NotificationTemplate) => {
    setSelectedTpl(tpl);
    setEditSubject(tpl.subject ?? "");
    setEditBody(tpl.body);
    setNeedsNativeReview(tpl.needs_native_review);
    setPreviewOut(null);
  };

  const handleSaveTemplate = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedTpl) return;
    try {
      const updated = await upsertTpl.mutateAsync({
        event_type: selectedTpl.event_type,
        channel: selectedTpl.channel,
        language: selectedTpl.language,
        subject:
          selectedTpl.channel === "SMS" || selectedTpl.channel === "WHATSAPP"
            ? null
            : editSubject.trim() || null,
        body: editBody,
        needs_native_review: needsNativeReview,
      });
      setSelectedTpl(updated);
      pushToast({
        variant: "success",
        title: t("common.saved"),
        message: t("notifications.admin.templateSaved"),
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

  const handlePreview = async () => {
    if (!selectedTpl) return;
    try {
      const res = await previewTpl.mutateAsync({
        channel: selectedTpl.channel,
        language: selectedTpl.language,
        subject:
          selectedTpl.channel === "SMS" || selectedTpl.channel === "WHATSAPP"
            ? null
            : editSubject.trim() || null,
        body: editBody,
      });
      setPreviewOut(res);
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  const templates = templatesQuery.data ?? [];
  const distinctEvents = Array.from(new Set(templates.map((x) => x.event_type))).sort();

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <FileText className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("notifications.admin.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("notifications.admin.subtitle")}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant={tab === "templates" ? "primary" : "secondary"}
              onClick={() => setTab("templates")}
            >
              {t("notifications.admin.templatesTab")}
            </Button>
            <Button
              type="button"
              variant={tab === "deliveries" ? "primary" : "secondary"}
              onClick={() => setTab("deliveries")}
            >
              {t("notifications.admin.deliveriesTab")}
            </Button>
          </div>
        </div>
      </section>

      {tab === "templates" ? (
        <div className="grid gap-6 lg:grid-cols-2">
          <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-bold text-slate-900">
                {t("notifications.admin.templateListTitle")}
              </h2>
              <select
                value={eventFilter}
                onChange={(e) => setEventFilter(e.target.value)}
                aria-label={t("notifications.admin.filterEventLabel")}
                className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs"
              >
                <option value="">{t("common.all")}</option>
                {distinctEvents.map((ev) => (
                  <option key={ev} value={ev}>
                    {ev}
                  </option>
                ))}
              </select>
            </div>

            {templatesQuery.isLoading ? (
              <LoadingState />
            ) : templatesQuery.error ? (
              <ErrorState
                message={mapApiError(templatesQuery.error).message}
                onRetry={() => void templatesQuery.refetch()}
              />
            ) : (
              <div className="max-h-[540px] space-y-2 overflow-y-auto pr-1">
                {templates.map((tpl) => (
                  <button
                    key={`${tpl.event_type}-${tpl.channel}-${tpl.language}`}
                    type="button"
                    onClick={() => selectForEdit(tpl)}
                    className={`w-full rounded-xl border p-3 text-left text-xs transition ${
                      selectedTpl?.id === tpl.id
                        ? "border-brand-500 bg-brand-50/50"
                        : "border-slate-200 bg-slate-50 hover:bg-slate-100"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono font-bold text-slate-900">
                        {tpl.event_type} · {tpl.channel} · {tpl.language.toUpperCase()}
                      </span>
                      <div className="flex gap-1">
                        <StatusChip label={`v${tpl.version}`} tone="neutral" />
                        {tpl.needs_native_review && (
                          <StatusChip label="NEEDS NATIVE REVIEW" tone="warning" />
                        )}
                      </div>
                    </div>
                    <p className="mt-1 truncate text-slate-600">{tpl.body}</p>
                  </button>
                ))}
              </div>
            )}
          </section>

          <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            {!selectedTpl ? (
              <EmptyState description={t("notifications.admin.selectTemplateHint")} />
            ) : (
              <form onSubmit={(e) => void handleSaveTemplate(e)} className="space-y-4">
                <div>
                  <h2 className="font-mono text-sm font-bold text-slate-900">
                    {selectedTpl.event_type} / {selectedTpl.channel} /{" "}
                    {selectedTpl.language.toUpperCase()}
                  </h2>
                  <p className="mt-1 text-xs text-slate-600">
                    {t("notifications.admin.placeholderHelp")}
                  </p>
                </div>

                {(selectedTpl.channel as ChannelName) !== "SMS" &&
                  (selectedTpl.channel as ChannelName) !== "WHATSAPP" && (
                    <div>
                      <label
                        htmlFor="tpl-subject"
                        className="mb-1 block text-xs font-semibold text-slate-700"
                      >
                        {t("notifications.admin.subjectLabel")}
                      </label>
                      <input
                        id="tpl-subject"
                        type="text"
                        value={editSubject}
                        onChange={(e) => setEditSubject(e.target.value)}
                        className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 text-sm"
                      />
                    </div>
                  )}

                <div>
                  <label
                    htmlFor="tpl-body"
                    className="mb-1 block text-xs font-semibold text-slate-700"
                  >
                    {t("notifications.admin.bodyLabel")}
                  </label>
                  <textarea
                    id="tpl-body"
                    rows={4}
                    required
                    value={editBody}
                    onChange={(e) => setEditBody(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 p-3 text-sm"
                  />
                </div>

                {selectedTpl.language === "ta" && (
                  <label className="flex items-center gap-2 text-xs text-slate-700">
                    <input
                      type="checkbox"
                      checked={needsNativeReview}
                      onChange={(e) => setNeedsNativeReview(e.target.checked)}
                    />
                    <span>{t("notifications.admin.needsReviewToggle")}</span>
                  </label>
                )}

                <div className="flex flex-wrap gap-2">
                  <Button type="button" variant="secondary" onClick={() => void handlePreview()}>
                    <Eye className="h-4 w-4" aria-hidden="true" />
                    <span>{t("notifications.admin.previewBtn")}</span>
                  </Button>
                  <Button type="submit" variant="primary" disabled={upsertTpl.isPending}>
                    <span>{t("notifications.admin.saveTemplateBtn")}</span>
                  </Button>
                </div>

                {previewOut && (
                  <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs">
                    <p className="font-bold text-slate-800">{t("notifications.admin.previewTitle")}</p>
                    {previewOut.subject && (
                      <p className="mt-1 font-semibold text-slate-900">{previewOut.subject}</p>
                    )}
                    <p className="mt-1 whitespace-pre-wrap text-slate-700">{previewOut.body}</p>
                    {previewOut.warnings.map((w) => (
                      <p key={w} className="mt-2 font-semibold text-amber-800">
                        {w}
                      </p>
                    ))}
                  </div>
                )}
              </form>
            )}
          </section>
        </div>
      ) : (
        <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <div className="rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-xs text-blue-950">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 shrink-0 text-blue-700" aria-hidden="true" />
              <span>{t("notifications.admin.maskedDeliveryBanner")}</span>
            </div>
          </div>

          <div className="flex flex-wrap gap-3">
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs"
            >
              <option value="">{t("notifications.admin.allStatuses")}</option>
              <option value="QUEUED">QUEUED</option>
              <option value="SENT">SENT</option>
              <option value="FAILED">FAILED</option>
              <option value="SUPPRESSED">SUPPRESSED</option>
            </select>
            <select
              value={channelFilter}
              onChange={(e) => setChannelFilter(e.target.value)}
              className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs"
            >
              <option value="">{t("notifications.admin.allChannels")}</option>
              <option value="IN_APP">IN_APP</option>
              <option value="EMAIL">EMAIL</option>
              <option value="SMS">SMS</option>
              <option value="WHATSAPP">WHATSAPP</option>
              <option value="PUSH">PUSH</option>
            </select>
          </div>

          {deliveriesQuery.isLoading ? (
            <LoadingState />
          ) : deliveriesQuery.error || !deliveriesQuery.data ? (
            <ErrorState
              message={mapApiError(deliveriesQuery.error).message}
              onRetry={() => void deliveriesQuery.refetch()}
            />
          ) : deliveriesQuery.data.items.length === 0 ? (
            <EmptyState description={t("notifications.admin.deliveriesEmpty")} />
          ) : (
            <div className="space-y-2">
              {deliveriesQuery.data.items.map((row) => (
                <div
                  key={row.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-xs"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono font-bold text-slate-900">
                        #{row.id} · {row.channel}
                      </span>
                      <StatusChip
                        label={row.status}
                        tone={
                          row.status === "SENT"
                            ? "success"
                            : row.status === "FAILED"
                              ? "danger"
                              : "info"
                        }
                      />
                      {row.suppressed_reason && (
                        <StatusChip label={row.suppressed_reason} tone="neutral" />
                      )}
                      {row.last_error_code && (
                        <StatusChip label={row.last_error_code} tone="danger" />
                      )}
                      {row.fallback_used && (
                        <StatusChip
                          label={`fallback:${row.requested_language}->${row.rendered_language}`}
                          tone="warning"
                        />
                      )}
                    </div>
                    <p className="font-mono text-slate-600">
                      Target: {row.masked_target ?? "-"} · Attempts: {row.attempts}
                    </p>
                  </div>

                  {row.status === "FAILED" && (
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={retryDelivery.isPending}
                      onClick={() => void retryDelivery.mutateAsync(row.id)}
                    >
                      <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t("notifications.admin.retryBtn")}</span>
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
