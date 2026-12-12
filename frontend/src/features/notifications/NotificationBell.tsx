import { Bell, CheckCheck, Settings } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { useAuthStore } from "../auth/store";
import {
  useMarkAllNotificationsReadMutation,
  useMarkNotificationReadMutation,
  useMyNotificationsQuery,
} from "./api";

export function NotificationBell() {
  const { t } = useTranslation();
  const user = useAuthStore((s) => s.user);
  const [open, setOpen] = useState(false);

  const query = useMyNotificationsQuery(false, 1, 8, Boolean(user));
  const markRead = useMarkNotificationReadMutation();
  const markAllRead = useMarkAllNotificationsReadMutation();

  if (!user) return null;

  const unreadCount = query.data?.unread_count ?? 0;
  const items = query.data?.items ?? [];

  return (
    <div className="relative">
      <button
        type="button"
        aria-label={t("notifications.bellAria", { count: unreadCount })}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="relative inline-flex min-h-[40px] min-w-[40px] items-center justify-center rounded-xl border border-slate-300 bg-white px-2.5 py-1.5 text-slate-700 hover:bg-slate-100"
      >
        <Bell className="h-4 w-4" aria-hidden="true" />
        {unreadCount > 0 && (
          <span
            data-testid="notification-unread-badge"
            className="ml-1 inline-flex min-w-[20px] items-center justify-center rounded-full bg-brand-600 px-1.5 py-0.5 text-[11px] font-bold text-white"
          >
            {unreadCount > 99 ? "99+" : unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label={t("notifications.title")}
          className="fixed inset-x-4 top-20 z-50 rounded-2xl border border-slate-200 bg-white p-4 shadow-xl sm:absolute sm:inset-x-auto sm:right-0 sm:top-12 sm:w-96"
        >
          <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
            <h2 className="text-sm font-bold text-slate-900">{t("notifications.title")}</h2>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={() => void markAllRead.mutateAsync()}
                disabled={markAllRead.isPending}
                className="inline-flex min-h-[32px] items-center gap-1 text-xs font-semibold text-brand-700 hover:underline"
              >
                <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{t("notifications.markAllRead")}</span>
              </button>
            )}
          </div>

          <div className="mt-3 max-h-72 space-y-2 overflow-y-auto">
            {items.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-600">
                {t("notifications.empty")}
              </p>
            ) : (
              items.map((item) => (
                <div
                  key={item.id}
                  className={`rounded-xl border p-2.5 text-xs ${
                    item.read_at
                      ? "border-slate-200 bg-slate-50 text-slate-700"
                      : "border-brand-200 bg-brand-50/70 text-slate-900"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <p className="font-semibold">{item.title}</p>
                    {!item.read_at && (
                      <button
                        type="button"
                        onClick={() => void markRead.mutateAsync(item.id)}
                        className="shrink-0 text-[11px] font-semibold text-brand-700 hover:underline"
                      >
                        {t("notifications.markRead")}
                      </button>
                    )}
                  </div>
                  <p className="mt-0.5 text-slate-600">{item.body}</p>
                  {item.deep_link && (
                    <Link
                      to={item.deep_link}
                      onClick={() => setOpen(false)}
                      className="mt-1 inline-block font-semibold text-brand-700 hover:underline"
                    >
                      {t("notifications.openLink")}
                    </Link>
                  )}
                </div>
              ))
            )}
          </div>

          <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs">
            <Link
              to="/notifications"
              onClick={() => setOpen(false)}
              className="font-semibold text-brand-700 hover:underline"
            >
              {t("notifications.viewAll")}
            </Link>
            <Link
              to="/notifications/preferences"
              onClick={() => setOpen(false)}
              className="inline-flex items-center gap-1 font-semibold text-slate-700 hover:text-slate-900"
            >
              <Settings className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("notifications.settingsBtn")}</span>
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}
