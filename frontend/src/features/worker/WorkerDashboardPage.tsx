import {
  Award,
  Bell,
  BookOpen,
  Briefcase,
  ClipboardCheck,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { StatusChip } from "../../components/StatusChip";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { mapApiError } from "../../services/errorMapper";
import { useAuthStore } from "../auth/store";
import { NextStepsCard } from "../help/NextStepsCard";
import { useWorkerTrainingPlanQuery } from "../training/api";
import {
  useExperiencesQuery,
  useMarkNotificationReadMutation,
  useWorkerAssessmentsQuery,
  useWorkerNotificationsQuery,
  useWorkerProfileQuery,
  useWorkerQualificationChoiceQuery,
  useWorkerSkillsQuery,
} from "./api";

export function WorkerDashboardPage() {
  const { t } = useTranslation();
  const user = useAuthStore((s) => s.user);

  const profileQuery = useWorkerProfileQuery();
  const experiencesQuery = useExperiencesQuery();
  const skillsQuery = useWorkerSkillsQuery();
  const choiceQuery = useWorkerQualificationChoiceQuery();
  const assessmentsQuery = useWorkerAssessmentsQuery();
  const trainingPlanQuery = useWorkerTrainingPlanQuery();
  const notificationsQuery = useWorkerNotificationsQuery();
  const markReadMutation = useMarkNotificationReadMutation();

  if (
    profileQuery.isLoading ||
    experiencesQuery.isLoading ||
    skillsQuery.isLoading ||
    choiceQuery.isLoading ||
    assessmentsQuery.isLoading
  ) {
    return <LoadingState />;
  }

  const firstError =
    profileQuery.error ??
    experiencesQuery.error ??
    skillsQuery.error ??
    choiceQuery.error ??
    assessmentsQuery.error;
  if (firstError) {
    const mapped = mapApiError(firstError);
    return (
      <ErrorState
        message={mapped.message}
        onRetry={() => {
          void profileQuery.refetch();
          void experiencesQuery.refetch();
          void skillsQuery.refetch();
          void choiceQuery.refetch();
          void assessmentsQuery.refetch();
        }}
      />
    );
  }

  const profile = profileQuery.data;
  const experiences = experiencesQuery.data ?? [];
  const skills = skillsQuery.data ?? [];
  const qualChoice = choiceQuery.data ?? null;
  const latestAssessment = (assessmentsQuery.data ?? [])[0] ?? null;
  const notifications = notificationsQuery.data ?? [];
  const unreadCount = notifications.filter((n) => n.read_at === null).length;

  const submittedExpCount = experiences.filter((e) => e.status === "SUBMITTED").length;
  const draftExpCount = experiences.filter((e) => e.status === "DRAFT").length;

  const confirmedSkillsCount = skills.filter((s) => s.status === "CONFIRMED").length;
  const declaredSkillsCount = skills.filter((s) => s.status === "DECLARED").length;
  const pct = profile?.completion_percentage ?? 0;
  const trainingPlan = trainingPlanQuery.data ?? null;

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold text-slate-900">
              {t("dashboard.welcome", { name: user?.name ?? "" })}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              {t("dashboard.signedInAs")}:{" "}
              <span className="font-semibold text-slate-900">
                {user ? t(`roles.${user.role}`) : ""}
              </span>
            </p>
          </div>
          {user && <StatusChip label={user.role} tone="success" />}
        </div>
      </section>

      <NextStepsCard />

      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {/* 1. Profile Completion (Real API) */}
        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-base font-bold text-slate-900">
                {t("worker.dashboard.profileCompletion")}
              </h2>
              <StatusChip label={`${pct}%`} tone={pct === 100 ? "success" : "info"} />
            </div>
            <div className="mt-3 h-3 w-full overflow-hidden rounded-full bg-slate-200">
              <div
                className="h-full rounded-full bg-brand-600 transition-all"
                style={{ width: `${pct}%` }}
                aria-label={t("worker.profile.completionLabel", { pct })}
              />
            </div>
            <p className="mt-3 text-sm text-slate-600">
              {profile && profile.missing_items.length > 0
                ? `${t("worker.dashboard.missingItems")}: ${profile.missing_items.join(", ")}`
                : t("worker.dashboard.allComplete")}
            </p>
          </div>
          <Link
            to="/worker/profile"
            className="mt-4 inline-flex min-h-[44px] items-center justify-center rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-100"
          >
            {t("worker.dashboard.editProfile")}
          </Link>
        </article>

        {/* 2. Work Experience Status (Real API) */}
        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                <Briefcase className="h-5 w-5 text-brand-600" aria-hidden="true" />
                <span>{t("worker.dashboard.experienceStatus")}</span>
              </h2>
              <StatusChip
                label={String(experiences.length)}
                tone={submittedExpCount > 0 ? "success" : "neutral"}
              />
            </div>
            <p className="mt-3 text-sm text-slate-700">
              {t("worker.dashboard.submittedCount", {
                submitted: submittedExpCount,
                draft: draftExpCount,
              })}
            </p>
          </div>
          <Link
            to="/worker/experience"
            className="mt-4 inline-flex min-h-[44px] items-center justify-center rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-100"
          >
            {t("worker.dashboard.manageExperience")}
          </Link>
        </article>

        {/* 3. Extracted & Declared Skills (Real API) */}
        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                <Sparkles className="h-5 w-5 text-brand-600" aria-hidden="true" />
                <span>{t("worker.dashboard.extractedSkills")}</span>
              </h2>
              <StatusChip
                label={String(confirmedSkillsCount + declaredSkillsCount)}
                tone={confirmedSkillsCount > 0 ? "info" : "neutral"}
              />
            </div>
            <p className="mt-3 text-sm text-slate-700">
              {t("worker.dashboard.skillsSummary", {
                confirmed: confirmedSkillsCount,
                declared: declaredSkillsCount,
              })}
            </p>
          </div>
          <Link
            to="/worker/skills"
            className="mt-4 inline-flex min-h-[44px] items-center justify-center rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-100"
          >
            {t("worker.dashboard.reviewSkills")}
          </Link>
        </article>

        {/* 4. Qualification Status (Real API) */}
        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                <Award className="h-5 w-5 text-brand-600" aria-hidden="true" />
                <span>{t("worker.dashboard.qualificationStatus")}</span>
              </h2>
              <StatusChip
                label={
                  qualChoice
                    ? t(`worker.qualifications.choiceStatus.${qualChoice.status}`)
                    : t("worker.dashboard.qualificationNoneChip")
                }
                tone={
                  qualChoice
                    ? qualChoice.status === "REVIEW_REQUESTED"
                      ? "info"
                      : qualChoice.status === "CONFIRMED_BY_ASSESSOR"
                        ? "success"
                        : "warning"
                    : "neutral"
                }
              />
            </div>
            <p className="mt-3 text-sm text-slate-700">
              {qualChoice
                ? t("worker.dashboard.qualificationChosenSummary", {
                    code: qualChoice.qualification_code,
                    title: qualChoice.qualification_title,
                  })
                : t("worker.dashboard.qualificationNoneDesc")}
            </p>
            {qualChoice?.assessor_review_note && (
              <p className="mt-2 rounded-lg bg-slate-50 p-2 text-xs text-slate-700">
                {qualChoice.assessor_review_note}
              </p>
            )}
          </div>
          <Link
            to="/worker/qualifications"
            className="mt-4 inline-flex min-h-[44px] items-center justify-center rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-100"
          >
            {t("worker.dashboard.viewSuggestions")}
          </Link>
        </article>

        {/* 5. Assessment Status (Real API) */}
        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                <ClipboardCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
                <span>{t("worker.dashboard.assessmentStatus")}</span>
              </h2>
              <StatusChip
                label={
                  latestAssessment
                    ? latestAssessment.status
                    : t("worker.dashboard.assessmentNoneChip")
                }
                tone={
                  latestAssessment
                    ? latestAssessment.status === "SCHEDULED"
                      ? "success"
                      : latestAssessment.status === "CANCELLED"
                        ? "danger"
                        : "info"
                    : "neutral"
                }
              />
            </div>
            <p className="mt-3 text-sm text-slate-700">
              {latestAssessment
                ? t("worker.dashboard.assessmentSummary", {
                    code: latestAssessment.qualification_code,
                    mode: latestAssessment.mode,
                    when: latestAssessment.scheduled_at
                      ? new Date(latestAssessment.scheduled_at).toLocaleString()
                      : t("worker.assessments.notYetScheduled"),
                  })
                : t("worker.dashboard.assessmentNoneDesc")}
            </p>
          </div>
          <Link
            to="/worker/assessment"
            className="mt-4 inline-flex min-h-[44px] items-center justify-center rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-100"
          >
            {t("worker.dashboard.viewAssessments")}
          </Link>
        </article>

        {/* 6. Competency Status (Coming soon) */}
        <article className="rounded-2xl border border-dashed border-slate-300 bg-white p-5">
          <div className="flex items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
              <ShieldCheck className="h-5 w-5 text-slate-500" aria-hidden="true" />
              <span>{t("worker.dashboard.competencyStatus")}</span>
            </h2>
            <StatusChip label={t("common.comingSoon")} tone="neutral" />
          </div>
          <p className="mt-3 text-sm text-slate-600">
            {t("worker.dashboard.competencySoon")}
          </p>
        </article>

        {/* 7. Skill Gaps (Coming soon) */}
        <article className="rounded-2xl border border-dashed border-slate-300 bg-white p-5">
          <div className="flex items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
              <TrendingUp className="h-5 w-5 text-slate-500" aria-hidden="true" />
              <span>{t("worker.dashboard.skillGaps")}</span>
            </h2>
            <StatusChip label={t("common.comingSoon")} tone="neutral" />
          </div>
          <p className="mt-3 text-sm text-slate-600">{t("worker.dashboard.gapsSoon")}</p>
        </article>

        {/* 8. Training Recommendations (Real API) */}
        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                <BookOpen className="h-5 w-5 text-brand-600" aria-hidden="true" />
                <span>{t("worker.dashboard.training")}</span>
              </h2>
              <StatusChip
                label={
                  trainingPlan
                    ? trainingPlan.modules.length > 0
                      ? t("worker.dashboard.trainingModulesChip", {
                          count: trainingPlan.modules.length,
                        })
                      : t("worker.dashboard.trainingNoneYetChip")
                    : t("worker.dashboard.trainingPendingChip")
                }
                tone={trainingPlan ? (trainingPlan.modules.length > 0 ? "success" : "info") : "neutral"}
              />
            </div>
            <p className="mt-3 text-sm text-slate-700">
              {trainingPlan ? trainingPlan.message : t("worker.dashboard.trainingWaitingSummary")}
            </p>
          </div>
          <Link
            to="/worker/training"
            className="mt-4 inline-flex min-h-[44px] items-center justify-center rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-100"
          >
            {t("worker.dashboard.viewTrainingBtn")}
          </Link>
        </article>

        {/* 9. Notifications (Real API) */}
        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                <Bell className="h-5 w-5 text-brand-600" aria-hidden="true" />
                <span>{t("worker.dashboard.notifications")}</span>
              </h2>
              <StatusChip
                label={
                  notificationsQuery.isLoading
                    ? t("common.loading")
                    : unreadCount > 0
                      ? t("worker.dashboard.unreadCount", { count: unreadCount })
                      : t("worker.dashboard.allRead")
                }
                tone={unreadCount > 0 ? "warning" : "neutral"}
              />
            </div>
            {notifications.length === 0 ? (
              <p className="mt-3 text-sm text-slate-600">
                {t("worker.dashboard.notificationsEmpty")}
              </p>
            ) : (
              <ul className="mt-3 space-y-2">
                {notifications.slice(0, 3).map((notif) => (
                  <li
                    key={notif.id}
                    className={`rounded-xl border p-2.5 text-xs ${
                      notif.read_at
                        ? "border-slate-200 bg-slate-50 text-slate-600"
                        : "border-brand-200 bg-brand-50/50 text-slate-900"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <p className="font-semibold">{notif.title}</p>
                      {!notif.read_at && (
                        <button
                          type="button"
                          onClick={() => void markReadMutation.mutateAsync(notif.id)}
                          className="shrink-0 font-semibold text-brand-700 hover:underline"
                        >
                          {t("worker.dashboard.markReadBtn")}
                        </button>
                      )}
                    </div>
                    <p className="mt-0.5">{notif.body}</p>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </article>
      </div>
    </div>
  );
}
