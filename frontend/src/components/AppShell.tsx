import { ReactNode, useState } from "react";
import { HelpCircle, LogOut, ShieldCheck } from "lucide-react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { logoutRequest } from "../features/auth/api";
import { useAuthStore, UserRole } from "../features/auth/store";
import { clearAllItemsForUser, countUnfinishedForUser } from "../features/evidence/db";
import { NotificationBell } from "../features/notifications/NotificationBell";
import { wipeAllOfflineData } from "../features/offline/vaultService";
import { Button } from "./Button";
import { ConnectivityBanner } from "./ConnectivityBanner";
import { LanguageSwitcher } from "./LanguageSwitcher";
import { LowDataToggle } from "./LowDataToggle";
import { StatusChip } from "./StatusChip";

export interface NavItem {
  to: string;
  labelKey: string;
  icon: ReactNode;
  end?: boolean;
}

interface AppShellProps {
  navItems: NavItem[];
  children: ReactNode;
}

function roleTone(role: UserRole): "info" | "warning" | "success" {
  if (role === "ADMIN") return "warning";
  if (role === "ASSESSOR") return "info";
  return "success";
}

export function AppShell({ navItems, children }: AppShellProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { user, refreshToken, clearSession } = useAuthStore();
  const [logoutUnfinishedCount, setLogoutUnfinishedCount] = useState<number | null>(null);

  const performLogout = async () => {
    if (refreshToken) {
      try {
        await logoutRequest(refreshToken);
      } catch {
        // Clear local session regardless of logout network outcome
      }
    }
    clearSession();
    if (user && user.role === "ASSESSOR") {
      try {
        await wipeAllOfflineData(user.id);
      } catch {
        // Ignore cleanup errors during logout
      }
    }
    navigate("/login", { replace: true });
  };

  const handleLogout = async () => {
    if (user && user.role === "ASSESSOR") {
      try {
        const pending = await countUnfinishedForUser(user.id);
        if (pending > 0) {
          setLogoutUnfinishedCount(pending);
          return;
        }
      } catch {
        // IndexedDB unavailable in non-supporting environments; proceed with logout
      }
    }
    await performLogout();
  };

  const handleClearQueueAndLogout = async () => {
    if (user) {
      try {
        await clearAllItemsForUser(user.id);
        await wipeAllOfflineData(user.id);
      } catch {
        // ignore cleanup error
      }
    }
    setLogoutUnfinishedCount(null);
    await performLogout();
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-xl focus:bg-brand-600 focus:px-4 focus:py-2 focus:text-sm focus:font-bold focus:text-white"
      >
        {t("a11y.skipToMain", { defaultValue: "Skip to main content" })}
      </a>
      <ConnectivityBanner />

      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-600 text-white">
              <ShieldCheck className="h-6 w-6" aria-hidden="true" />
            </div>
            <div>
              <p className="text-lg font-bold leading-tight text-slate-900">{t("app.name")}</p>
              <p className="text-xs text-slate-600">{t("app.tagline")}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <LowDataToggle />
            <LanguageSwitcher />
            {user && (
              <>
                <NotificationBell />
                <Link
                  to="/help"
                  aria-label={t("help.title")}
                  className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-slate-300 bg-white px-2.5 py-1.5 text-slate-800 hover:bg-slate-100"
                >
                  <HelpCircle className="h-4 w-4" aria-hidden="true" />
                </Link>
                <div className="hidden items-center gap-2 sm:flex">
                  <span className="text-sm font-semibold text-slate-800">{user.name}</span>
                  <StatusChip label={t(`roles.${user.role}`)} tone={roleTone(user.role)} />
                </div>
                <button
                  type="button"
                  onClick={() => void handleLogout()}
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-sm font-semibold text-slate-800 hover:bg-slate-100"
                >
                  <LogOut className="h-4 w-4" aria-hidden="true" />
                  <span>{t("common.logout")}</span>
                </button>
              </>
            )}
          </div>
        </div>
      </header>

      <div className="mx-auto flex max-w-7xl gap-6 px-4 pb-24 pt-6 md:pb-8">
        <aside
          aria-label="Primary navigation"
          className="hidden w-64 shrink-0 md:block"
        >
          <nav className="sticky top-24 space-y-1 rounded-2xl border border-slate-200 bg-white p-3">
            {navItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  [
                    "flex min-h-[44px] items-center gap-3 rounded-xl px-3 py-2 text-sm font-semibold transition-colors",
                    isActive
                      ? "bg-brand-600 text-white"
                      : "text-slate-700 hover:bg-slate-100",
                  ].join(" ")
                }
              >
                <span aria-hidden="true">{item.icon}</span>
                <span>{t(item.labelKey)}</span>
              </NavLink>
            ))}
          </nav>
        </aside>

        <main id="main-content" tabIndex={-1} className="min-w-0 flex-1">
          {children}
        </main>
      </div>

      {/* Mobile bottom navigation bar */}
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-30 flex overflow-x-auto border-t border-slate-200 bg-white px-2 py-1.5 md:hidden"
      >
        {navItems.slice(0, 5).map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) =>
              [
                "flex min-w-[72px] flex-1 flex-col items-center justify-center gap-1 rounded-xl px-2 py-1.5 text-[11px] font-semibold",
                isActive ? "bg-brand-50 text-brand-700" : "text-slate-600",
              ].join(" ")
            }
          >
            <span aria-hidden="true">{item.icon}</span>
            <span className="truncate">{t(item.labelKey)}</span>
          </NavLink>
        ))}
      </nav>

      {logoutUnfinishedCount !== null && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="logout-queue-title"
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              setLogoutUnfinishedCount(null);
            }
          }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
        >
          <div className="w-full max-w-md space-y-4 rounded-2xl bg-white p-6 shadow-xl">
            <h2 id="logout-queue-title" className="text-lg font-bold text-slate-900">
              {t("common.logoutQueueTitle")}
            </h2>
            <p className="text-sm text-slate-700">
              {t("common.logoutQueueBody", { count: logoutUnfinishedCount })}
            </p>
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:justify-end">
              <Button
                type="button"
                variant="secondary"
                onClick={() => setLogoutUnfinishedCount(null)}
              >
                {t("common.cancel", { defaultValue: "Cancel" })}
              </Button>
              <Button
                type="button"
                variant="danger"
                onClick={() => void handleClearQueueAndLogout()}
              >
                {t("common.logoutQueueClearBtn")}
              </Button>
              <Button
                type="button"
                variant="primary"
                onClick={() => {
                  setLogoutUnfinishedCount(null);
                  void performLogout();
                }}
              >
                {t("common.logoutQueueKeepBtn")}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
