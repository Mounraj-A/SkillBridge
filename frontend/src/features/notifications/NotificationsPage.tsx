import { Bell, Check, CheckCheck, Settings, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { Button } from "../../components/Button";
import { useLowDataMode } from "../../components/lowDataMode";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import {
  useMarkAllNotificationsReadMutation,
  useMarkNotificationReadMutation,
  useMyNotificationsQuery,
} from "./api";

export function NotificationsPage() {
  const { t } = useTranslation();
  const { profile } = useLowDataMode();
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [page, setPage] = useState(1);

  const query = useMyNotificationsQuery(unreadOnly, page, profile.pageSize);
  const markRead = useMarkNotificationReadMutation();
  const markAllRead = useMarkAllNotificationsReadMutation();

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

  const data = query.data;

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <Bell className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("notifications.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("notifications.subtitle")}</p>
          </div>

          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant={unreadOnly ? "primary" : "secondary"}
              onClick={() => {
                setPage(1);
                setUnreadOnly((v) => !v);
              }}
            >
              {unreadOnly ? t("notifications.showingUnread") : t("notifications.filterUnread")}
            </Button>
            {data.unread_count > 0 && (
              <Button
                type="button"
                variant="secondary"
                disabled={markAllRead.isPending}
                onClick={() => void markAllRead.mutateAsync()}
              >
                <CheckCheck className="h-4 w-4" aria-hidden="true" />
                <span>{t("notifications.markAllRead")}</span>
              </Button>
            )}
            <Link
              to="/notifications/preferences"
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
            >
              <Settings className="h-4 w-4" aria-hidden="true" />
              <span>{t("notifications.settingsBtn")}</span>
            </Link>
          </div>
        </div>

        <div className="mt-4 rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-xs text-blue-950">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 shrink-0 text-blue-700" aria-hidden="true" />
            <span>{t("notifications.contentFreeNotice")}</span>
          </div>
        </div>
      </section>

      {data.items.length === 0 ? (
        <EmptyState description={t("notifications.empty")} />
      ) : (
        <div className="space-y-3">
          {data.items.map((item) => (
            <article
              key={item.id}
              className={`rounded-2xl border p-5 shadow-sm ${
                item.read_at
                  ? "border-slate-200 bg-white"
                  : "border-brand-300 bg-brand-50/40"
              }`}
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-base font-bold text-slate-900">{item.title}</h2>
                    {item.mandatory && (
                      <StatusChip label={t("notifications.mandatoryBadge")} tone="warning" />
                    )}
                    {!item.read_at && (
                      <StatusChip label={t("notifications.unreadBadge")} tone="info" />
                    )}
                  </div>
                  <p className="text-sm text-slate-700">{item.body}</p>
                  <p className="text-xs text-slate-500">
                    {new Date(item.created_at).toLocaleString()}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {item.deep_link && (
                    <Link
                      to={item.deep_link}
                      className="inline-flex min-h-[40px] items-center rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-sm font-semibold text-brand-700 hover:bg-slate-50"
                    >
                      {t("notifications.openLink")}
                    </Link>
                  )}
                  {!item.read_at && (
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={markRead.isPending}
                      onClick={() => void markRead.mutateAsync(item.id)}
                    >
                      <Check className="h-4 w-4" aria-hidden="true" />
                      <span>{t("notifications.markRead")}</span>
                    </Button>
                  )}
                </div>
              </div>
            </article>
          ))}

          {data.total > data.page_size && (
            <div className="flex items-center justify-between pt-2">
              <Button
                type="button"
                variant="secondary"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                {t("common.previous")}
              </Button>
              <span className="text-xs text-slate-600">
                {t("notifications.pageStatus", {
                  page,
                  totalPages: Math.max(1, Math.ceil(data.total / data.page_size)),
                })}
              </span>
              <Button
                type="button"
                variant="secondary"
                disabled={page * data.page_size >= data.total}
                onClick={() => setPage((p) => p + 1)}
              >
                {t("common.next")}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
