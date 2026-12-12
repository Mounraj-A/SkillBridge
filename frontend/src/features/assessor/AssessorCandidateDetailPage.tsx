import {
  AlertTriangle,
  Award,
  BookOpen,
  Briefcase,
  Calendar,
  ClipboardCheck,
  ExternalLink,
  FileText,
  PlayCircle,
  ShieldAlert,
  Sparkles,
  UserCircle,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { fetchCandidateDocumentUrl, useAssessorCandidateDetailQuery } from "./api";

type DossierTab = "profile" | "experience" | "skills" | "documents" | "qualification";

export function AssessorCandidateDetailPage() {
  const { assignmentId } = useParams<{ assignmentId: string }>();
  const idNum = Number(assignmentId);
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const [activeTab, setActiveTab] = useState<DossierTab>("profile");
  const [openingDocId, setOpeningDocId] = useState<number | null>(null);

  const query = useAssessorCandidateDetailQuery(idNum);

  if (query.isLoading) return <LoadingState />;
  if (query.error || !query.data) {
    const mapped = mapApiError(query.error);
    return (
      <ErrorState
        message={mapped.backendMessage || mapped.message}
        onRetry={() => void query.refetch()}
      />
    );
  }

  const d = query.data;

  const handleOpenDocument = async (docId: number) => {
    setOpeningDocId(docId);
    try {
      // Fresh presigned URL fetched on click, opened immediately, never persisted in state.
      const res = await fetchCandidateDocumentUrl(d.assignment.id, docId);
      window.open(res.url, "_blank", "noopener,noreferrer");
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
    } finally {
      setOpeningDocId(null);
    }
  };

  const tabs: Array<{ key: DossierTab; label: string; icon: typeof UserCircle }> = [
    { key: "profile", label: t("assessor.detail.tabs.profile"), icon: UserCircle },
    { key: "experience", label: t("assessor.detail.tabs.experience"), icon: Briefcase },
    { key: "skills", label: t("assessor.detail.tabs.skills"), icon: Sparkles },
    { key: "documents", label: t("assessor.detail.tabs.documents"), icon: FileText },
    { key: "qualification", label: t("assessor.detail.tabs.qualification"), icon: Award },
  ];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <Link
                to="/assessor/candidates"
                className="text-xs font-semibold text-brand-700 hover:underline"
              >
                ← {t("assessor.detail.backToCandidates")}
              </Link>
              <StatusChip label={d.assignment.status} tone="info" />
              <StatusChip label={d.assignment.mode} tone="neutral" />
              {d.assignment.is_illustrative && (
                <StatusChip label={t("worker.qualifications.illustrativeBadge")} tone="warning" />
              )}
            </div>
            <h1 className="mt-2 text-2xl font-bold text-slate-900">{d.profile.worker_name}</h1>
            <p className="mt-1 text-sm text-slate-600">
              {d.assignment.qualification_code} (v{d.assignment.qualification_version}) —{" "}
              {d.assignment.qualification_title}
            </p>
          </div>

          <div className="flex flex-wrap gap-2">
            <Link
              to={`/assessor/candidates/${d.assignment.id}/qualification`}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
            >
              <Award className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.detail.reviewQualBtn")}</span>
            </Link>
            <Link
              to={`/assessor/schedule?assignmentId=${d.assignment.id}`}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
            >
              <Calendar className="h-4 w-4" aria-hidden="true" />
              <span>{t("assessor.detail.rescheduleBtn")}</span>
            </Link>
            {d.assignment.status === "SCHEDULED" && (
              <Link
                to={`/assessor/candidates/${d.assignment.id}/start`}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700"
              >
                <PlayCircle className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.candidates.startBtn")}</span>
              </Link>
            )}
            {(d.assignment.status === "IN_PROGRESS" ||
              d.assignment.status === "SUBMITTED_BY_ASSESSOR" ||
              d.assignment.status === "UNDER_REVIEW") && (
              <Link
                to={`/assessor/candidates/${d.assignment.id}/checklist`}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-brand-300 bg-brand-50 px-4 py-2 text-sm font-semibold text-brand-800 hover:bg-brand-100"
              >
                <ClipboardCheck className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.candidates.checklistBtn")}</span>
              </Link>
            )}
            {(d.assignment.status === "SUBMITTED_BY_ASSESSOR" ||
              d.assignment.status === "UNDER_REVIEW" ||
              d.assignment.status === "GAP_ANALYSIS_DONE" ||
              d.assignment.status === "AWAITING_FINAL_DECISION" ||
              d.assignment.status === "APPROVED") && (
              <Link
                to={`/assessor/candidates/${d.assignment.id}/gaps`}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 px-4 py-2 text-sm font-semibold text-amber-900 hover:bg-amber-100"
              >
                <ShieldAlert className="h-4 w-4" aria-hidden="true" />
                <span>{t("assessor.gaps.openGapReviewBtn")}</span>
              </Link>
            )}
            {(d.assignment.status === "GAP_ANALYSIS_DONE" ||
              d.assignment.status === "AWAITING_FINAL_DECISION" ||
              d.assignment.status === "APPROVED" ||
              d.assignment.status === "REJECTED" ||
              d.assignment.status === "REASSESSMENT_REQUIRED") && (
              <>
                <Link
                  to={`/assessor/candidates/${d.assignment.id}/training`}
                  className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-brand-300 bg-brand-50 px-4 py-2 text-sm font-semibold text-brand-800 hover:bg-brand-100"
                >
                  <BookOpen className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.training.openReviewBtn")}</span>
                </Link>
                <Link
                  to={`/assessor/candidates/${d.assignment.id}/reports`}
                  className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-slate-300 bg-slate-50 px-4 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-100"
                >
                  <FileText className="h-4 w-4" aria-hidden="true" />
                  <span>{t("assessor.reports.openReportsBtn")}</span>
                </Link>
              </>
            )}
          </div>
        </div>

        {/* Accessible Tabs */}
        <div
          role="tablist"
          aria-label={t("assessor.detail.tabsAria")}
          className="mt-6 flex flex-wrap gap-2 border-t border-slate-100 pt-4"
        >
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const selected = activeTab === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setActiveTab(tab.key)}
                className={`inline-flex min-h-[44px] items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${
                  selected
                    ? "bg-brand-600 text-white"
                    : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </section>

      {activeTab === "profile" && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h2 className="text-lg font-bold text-slate-900">
            {t("assessor.detail.tabs.profile")}
          </h2>
          <dl className="mt-4 grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.detail.profile.trade")}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">{d.profile.trade ?? "—"}</dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.detail.profile.years")}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">
                {d.profile.years_experience ?? "—"}
              </dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.detail.profile.location")}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">{d.profile.location ?? "—"}</dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.detail.profile.language")}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">{d.profile.preferred_language}</dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.detail.profile.completion")}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">
                {d.profile.profile_completion_percentage}%
              </dd>
            </div>
            <div>
              <dt className="text-xs font-semibold uppercase text-slate-500">
                {t("assessor.detail.profile.mediaConsent")}
              </dt>
              <dd className="mt-1">
                <StatusChip
                  label={
                    d.media_consent_granted
                      ? t("assessor.detail.profile.mediaGranted")
                      : t("assessor.detail.profile.mediaMissing")
                  }
                  tone={d.media_consent_granted ? "success" : "warning"}
                />
              </dd>
            </div>
          </dl>
        </section>
      )}

      {activeTab === "experience" && (
        <section className="space-y-4">
          {d.experiences.length === 0 ? (
            <EmptyState description={t("assessor.detail.noExperiences")} />
          ) : (
            d.experiences.map((exp) => (
              <article
                key={exp.id}
                className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-base font-bold text-slate-900">
                    {exp.role_title ?? exp.trade ?? t("assessor.detail.experienceUntitled")}
                  </h3>
                  <StatusChip label={exp.status} tone="neutral" />
                </div>
                <p className="mt-1 text-xs text-slate-600">
                  {exp.employer_name ?? "—"} •{" "}
                  {exp.years_experience !== null ? `${exp.years_experience} yrs` : "—"}
                </p>
                {exp.daily_activities && (
                  <p className="mt-2 text-sm text-slate-700">{exp.daily_activities}</p>
                )}
                <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <p className="text-xs font-bold uppercase text-slate-500">
                    {t("assessor.detail.originalDescriptionLabel")}
                  </p>
                  <p className="mt-1 whitespace-pre-wrap text-sm text-slate-800">
                    {exp.original_description}
                  </p>
                </div>
              </article>
            ))
          )}
        </section>
      )}

      {activeTab === "skills" && (
        <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <div
            role="note"
            className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-sm font-medium text-amber-950"
          >
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
            <span>{t("assessor.detail.skillsClaimedBanner")}</span>
          </div>

          {d.skills.length === 0 ? (
            <EmptyState description={t("assessor.detail.noSkills")} />
          ) : (
            <ul className="divide-y divide-slate-100">
              {d.skills.map((skill) => (
                <li
                  key={skill.id}
                  className="flex flex-wrap items-center justify-between gap-3 py-3"
                >
                  <div>
                    <p className="text-sm font-bold text-slate-900">{skill.skill_name}</p>
                    {skill.confidence !== null && (
                      <p className="text-xs text-slate-500">
                        AI confidence: {(skill.confidence * 100).toFixed(0)}%
                      </p>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusChip
                      label={
                        skill.source === "AI"
                          ? t("assessor.detail.skillSourceAi")
                          : t("assessor.detail.skillSourceManual")
                      }
                      tone={skill.source === "AI" ? "info" : "neutral"}
                    />
                    <StatusChip
                      label={skill.status}
                      tone={skill.status === "CONFIRMED" ? "info" : "warning"}
                    />
                    <StatusChip label={t("assessor.detail.claimedChip")} tone="warning" />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {activeTab === "documents" && (
        <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <p className="text-xs text-slate-600">{t("assessor.detail.documentsPrivacyNote")}</p>
          {d.documents.length === 0 ? (
            <EmptyState description={t("assessor.detail.noDocuments")} />
          ) : (
            <ul className="space-y-3">
              {d.documents.map((doc) => (
                <li
                  key={doc.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <StatusChip label={doc.doc_type} tone="neutral" />
                      <span className="text-sm font-bold text-slate-900">
                        {doc.original_filename}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-600">
                      {doc.mime_type} • {(doc.size_bytes / 1024).toFixed(1)} KB
                    </p>
                  </div>

                  <Button
                    type="button"
                    variant="secondary"
                    disabled={openingDocId === doc.id}
                    onClick={() => void handleOpenDocument(doc.id)}
                  >
                    <ExternalLink className="h-4 w-4" aria-hidden="true" />
                    <span>{t("assessor.detail.openDocumentBtn")}</span>
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {activeTab === "qualification" && (
        <section className="space-y-4">
          {d.qualification_choice && (
            <article className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-lg font-bold text-slate-900">
                  {d.qualification_choice.qualification_code}:{" "}
                  {d.qualification_choice.qualification_title}
                </h2>
                <StatusChip label={d.qualification_choice.status} tone="info" />
              </div>
              {d.qualification_choice.note && (
                <p className="mt-2 text-sm text-slate-700">
                  <strong>{t("assessor.detail.workerNoteLabel")}: </strong>
                  {d.qualification_choice.note}
                </p>
              )}
              {d.qualification_choice.assessor_review_note && (
                <p className="mt-2 rounded-lg bg-slate-50 p-2.5 text-xs text-slate-800">
                  <strong>{t("assessor.detail.assessorNoteLabel")}: </strong>
                  {d.qualification_choice.assessor_review_note}
                </p>
              )}
            </article>
          )}

          {d.latest_match_summary && (
            <article className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
              <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{d.latest_match_summary.disclaimer}</span>
              </div>
              <ul className="mt-4 space-y-2.5">
                {d.latest_match_summary.suggestions.map((s) => (
                  <li key={s.id} className="rounded-xl border border-slate-200 p-3 text-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-bold text-slate-900">
                        {s.qualification_code}: {s.qualification_title}
                      </span>
                      <StatusChip label={`${s.band} (${s.score.toFixed(2)})`} tone="info" />
                    </div>
                    <p className="mt-1 text-xs text-slate-600">{s.explanation}</p>
                  </li>
                ))}
              </ul>
            </article>
          )}

          <article className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <h3 className="text-base font-bold text-slate-900">
              {t("assessor.detail.previousAssessmentsTitle")}
            </h3>
            {d.previous_assessments.length === 0 ? (
              <p className="mt-2 text-sm text-slate-600">
                {t("assessor.detail.noPreviousAssessments")}
              </p>
            ) : (
              <ul className="mt-3 space-y-2 text-sm">
                {d.previous_assessments.map((prev) => (
                  <li
                    key={prev.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3"
                  >
                    <span>
                      #{prev.id} • {prev.qualification_code} (v{prev.qualification_version})
                    </span>
                    <StatusChip label={prev.status} tone="neutral" />
                  </li>
                ))}
              </ul>
            )}
          </article>
        </section>
      )}
    </div>
  );
}
