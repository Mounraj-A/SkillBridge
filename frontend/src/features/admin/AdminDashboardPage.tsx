import { Award, ClipboardCheck, UserCheck, Users } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { mapApiError } from "../../services/errorMapper";
import { useAuthStore } from "../auth/store";
import { NextStepsCard } from "../help/NextStepsCard";
import { useAdminDashboardQuery } from "./api";

export function AdminDashboardPage() {
  const { t } = useTranslation();
  const user = useAuthStore((s) => s.user);
  const query = useAdminDashboardQuery();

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

  const kpis = query.data;
  const statusEntries = Object.entries(kpis.assignments_by_status);

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold text-slate-900">
              {t("dashboard.welcome", { name: user?.name ?? "" })}
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("admin.dashboard.subtitle")}</p>
          </div>
          {user && <StatusChip label={user.role} tone="info" />}
        </div>
      </section>

      <NextStepsCard />

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-600">
              {t("admin.dashboard.totalWorkers")}
            </h2>
            <Users className="h-5 w-5 text-brand-600" aria-hidden="true" />
          </div>
          <p className="mt-3 text-3xl font-bold text-slate-900">{kpis.total_workers}</p>
          <Link
            to="/admin/users"
            className="mt-3 inline-block text-xs font-semibold text-brand-700 hover:underline"
          >
            {t("admin.dashboard.manageUsers")}
          </Link>
        </article>

        <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-600">
              {t("admin.dashboard.assessors")}
            </h2>
            <UserCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
          </div>
          <p className="mt-3 text-3xl font-bold text-slate-900">
            {kpis.active_assessors}{" "}
            <span className="text-base font-normal text-slate-500">
              / {kpis.total_assessors}
            </span>
          </p>
          <Link
            to="/admin/assessors"
            className="mt-3 inline-block text-xs font-semibold text-brand-700 hover:underline"
          >
            {t("admin.dashboard.manageAssessors")}
          </Link>
        </article>

        <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-600">
              {t("admin.dashboard.qualifications")}
            </h2>
            <Award className="h-5 w-5 text-brand-600" aria-hidden="true" />
          </div>
          <p className="mt-3 text-3xl font-bold text-slate-900">
            {kpis.active_qualifications}{" "}
            <span className="text-base font-normal text-slate-500">
              / {kpis.total_qualifications}
            </span>
          </p>
          <Link
            to="/admin/qualifications"
            className="mt-3 inline-block text-xs font-semibold text-brand-700 hover:underline"
          >
            {t("admin.dashboard.manageQualifications")}
          </Link>
        </article>

        <article className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-600">
              {t("admin.dashboard.assessments")}
            </h2>
            <ClipboardCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
          </div>
          <p className="mt-3 text-3xl font-bold text-slate-900">{kpis.total_assignments}</p>
          <Link
            to="/admin/assessments"
            className="mt-3 inline-block text-xs font-semibold text-brand-700 hover:underline"
          >
            {t("admin.dashboard.manageAssessments")}
          </Link>
        </article>
      </div>

      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-bold text-slate-900">
          {t("admin.dashboard.assignmentsByStatus")}
        </h2>
        {statusEntries.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">{t("admin.dashboard.noAssignments")}</p>
        ) : (
          <div className="mt-3 flex flex-wrap gap-2">
            {statusEntries.map(([st, cnt]) => (
              <StatusChip key={st} label={`${st}: ${cnt}`} tone="info" />
            ))}
          </div>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold text-slate-900">
            Governance & Suppressed Operations Summary
          </h2>
          <Link
            to="/admin/gaps"
            className="text-xs font-semibold text-brand-700 hover:underline"
          >
            Open Full Analytics
          </Link>
        </div>
        <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {[
            {
              label: "Verified Evidence",
              val: kpis.evidence_verified_count,
              sup: kpis.evidence_verified_suppressed,
            },
            {
              label: "Final Reports",
              val: kpis.reports_final_count,
              sup: kpis.reports_final_suppressed,
            },
            {
              label: "Completed Enrolments",
              val: kpis.completed_enrolments_count,
              sup: kpis.completed_enrolments_suppressed,
            },
            {
              label: "Open Appeals",
              val: kpis.open_appeals_count,
              sup: kpis.open_appeals_suppressed,
            },
            {
              label: "Pending Corrections",
              val: kpis.pending_corrections_count,
              sup: false,
            },
          ].map((item) => (
            <div
              key={item.label}
              className="rounded-xl border border-slate-200 bg-slate-50 p-3"
            >
              <div className="text-xs text-slate-600">{item.label}</div>
              <div className="mt-1 font-mono text-lg font-bold text-slate-900">
                {item.sup
                  ? `fewer than ${kpis.suppression_threshold ?? 5}`
                  : (item.val ?? 0)}
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
