import {
  Bell,
  Calendar,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  FileSearch,
  PlayCircle,
  RefreshCw,
  Users,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import { useAuthStore } from "../auth/store";
import { NextStepsCard } from "../help/NextStepsCard";
import { useAssessorDashboardQuery } from "./api";

export function AssessorDashboardPage() {
  const { t } = useTranslation();
  const user = useAuthStore((s) => s.user);
  const query = useAssessorDashboardQuery();

  if (query.isLoading) return <LoadingState />;
  if (query.error) {
    const mapped = mapApiError(query.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void query.refetch()}
      />
    );
  }

  const m = query.data;
  if (!m) return null;

  const cards = [
    {
      label: t("assessor.dashboard.assigned"),
      value: m.assigned,
      icon: Users,
      tone: "info" as const,
    },
    {
      label: t("assessor.dashboard.pendingSchedule"),
      value: m.pending,
      icon: Clock,
      tone: "warning" as const,
    },
    {
      label: t("assessor.dashboard.scheduled"),
      value: m.scheduled,
      icon: Calendar,
      tone: "success" as const,
    },
    {
      label: t("assessor.dashboard.inProgress"),
      value: m.in_progress,
      icon: PlayCircle,
      tone: "info" as const,
    },
    {
      label: t("assessor.dashboard.completed"),
      value: m.completed,
      icon: CheckCircle2,
      tone: "success" as const,
    },
    {
      label: t("assessor.dashboard.reassessment"),
      value: m.reassessment_requested,
      icon: RefreshCw,
      tone: "warning" as const,
    },
    {
      label: t("assessor.dashboard.notifications"),
      value: m.unread_notifications,
      icon: Bell,
      tone: m.unread_notifications > 0 ? ("warning" as const) : ("neutral" as const),
    },
  ];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold text-slate-900">
              {t("dashboard.welcome", { name: user?.name ?? t("auth.roles.ASSESSOR") })}
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("assessor.dashboard.subtitle")}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link
              to="/assessor/candidates"
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
            >
              <Users className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.dashboard.viewCandidatesBtn")}</span>
            </Link>
            <Link
              to="/assessor/schedule"
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
            >
              <Calendar className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.dashboard.scheduleBtn")}</span>
            </Link>
          </div>
        </div>
      </section>

      <NextStepsCard />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {cards.map((card) => {
          const Icon = card.icon;
          return (
            <article
              key={card.label}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-bold uppercase tracking-wide text-slate-500">
                  {card.label}
                </span>
                <Icon className="h-4 w-4 text-brand-600" aria-hidden="true" />
              </div>
              <div className="mt-3 flex items-center justify-between">
                <span className="text-3xl font-extrabold text-slate-900">{card.value}</span>
                <StatusChip label={String(card.value)} tone={card.tone} />
              </div>
            </article>
          );
        })}

        {/* Pending Evidence Verification (honestly marked not available yet) */}
        <article className="rounded-2xl border border-dashed border-slate-300 bg-white p-5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-bold uppercase tracking-wide text-slate-500">
              {t("assessor.dashboard.pendingEvidence")}
            </span>
            <FileSearch className="h-4 w-4 text-slate-500" aria-hidden="true" />
          </div>
          <div className="mt-3 flex items-center justify-between gap-2">
            <span className="text-3xl font-extrabold text-slate-400">
              {m.pending_evidence_verification}
            </span>
            <StatusChip label={t("assessor.dashboard.notAvailableYet")} tone="neutral" />
          </div>
          <p className="mt-2 text-xs text-slate-600">
            {m.pending_evidence_verification_note}
          </p>
        </article>
      </div>

      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
          <ClipboardCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
          <span>{t("assessor.dashboard.quickActions")}</span>
        </h2>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <Link
            to="/assessor/candidates"
            className="flex min-h-[48px] items-center justify-between rounded-xl border border-slate-200 px-4 py-3 text-sm font-semibold text-slate-900 hover:bg-slate-50"
          >
            <span>{t("assessor.dashboard.openCandidatesList")}</span>
            <span className="text-brand-700">→</span>
          </Link>
          <Link
            to="/assessor/schedule"
            className="flex min-h-[48px] items-center justify-between rounded-xl border border-slate-200 px-4 py-3 text-sm font-semibold text-slate-900 hover:bg-slate-50"
          >
            <span>{t("assessor.dashboard.openSchedule")}</span>
            <span className="text-brand-700">→</span>
          </Link>
        </div>
      </section>
    </div>
  );
}
