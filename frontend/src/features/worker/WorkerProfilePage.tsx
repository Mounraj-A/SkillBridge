import { FormEvent, useEffect, useState } from "react";
import { Download, Save, Shield, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { StatusChip } from "../../components/StatusChip";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  ConsentType,
  exportWorkerData,
  requestWorkerDeletion,
  useConsentsQuery,
  usePostConsentMutation,
  useUpdateProfileMutation,
  useWorkerProfileQuery,
} from "./api";

const CONSENT_TYPES: ConsentType[] = ["DATA", "MEDIA", "GPS", "AI", "RESEARCH"];
const CONSENT_VERSION = "1.0";

export function WorkerProfilePage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const profileQuery = useWorkerProfileQuery();
  const consentsQuery = useConsentsQuery();
  const updateProfile = useUpdateProfileMutation();
  const postConsent = usePostConsentMutation();

  const [trade, setTrade] = useState("");
  const [yearsExperience, setYearsExperience] = useState("");
  const [location, setLocation] = useState("");
  const [dob, setDob] = useState("");
  const [gender, setGender] = useState("");
  const [preferredLanguage, setPreferredLanguage] = useState("en");

  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [deleteReason, setDeleteReason] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    const p = profileQuery.data;
    if (p) {
      setTrade(p.trade ?? "");
      setYearsExperience(p.years_experience !== null ? String(p.years_experience) : "");
      setLocation(p.location ?? "");
      setDob(p.dob ?? "");
      setGender(p.gender ?? "");
      setPreferredLanguage(p.preferred_language || "en");
    }
  }, [profileQuery.data]);

  const showMappedError = (err: unknown) => {
    const mapped = mapApiError(err);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: mapped.message,
      traceId: mapped.traceId,
      code: mapped.code,
      status: mapped.status,
    });
  };

  if (profileQuery.isLoading || consentsQuery.isLoading) {
    return <LoadingState />;
  }

  const err = profileQuery.error ?? consentsQuery.error;
  if (err) {
    const mapped = mapApiError(err);
    return (
      <ErrorState
        message={mapped.message}
        onRetry={() => {
          void profileQuery.refetch();
          void consentsQuery.refetch();
        }}
      />
    );
  }

  const profile = profileQuery.data;
  const currentConsents = consentsQuery.data?.current ?? {};

  const handleProfileSave = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await updateProfile.mutateAsync({
        trade: trade.trim() || null,
        years_experience: yearsExperience !== "" ? Number(yearsExperience) : null,
        location: location.trim() || null,
        dob: dob || null,
        gender: gender.trim() || null,
        preferred_language: preferredLanguage,
      });
      pushToast({
        variant: "success",
        title: t("worker.profile.title"),
        message: t("worker.profile.saved"),
      });
    } catch (error) {
      showMappedError(error);
    }
  };

  const handleConsentToggle = async (consentType: ConsentType, granted: boolean) => {
    try {
      await postConsent.mutateAsync({
        consent_type: consentType,
        version: CONSENT_VERSION,
        granted,
      });
      pushToast({
        variant: "success",
        title: t(`worker.consents.types.${consentType}.title`),
        message: t("worker.consents.updated"),
      });
    } catch (error) {
      showMappedError(error);
    }
  };

  const handleExport = async () => {
    setExporting(true);
    try {
      const exported = await exportWorkerData();
      const blob = new Blob([JSON.stringify(exported, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      try {
        const a = document.createElement("a");
        a.href = url;
        a.download = `skillbridge-personal-data-${profile?.id ?? "me"}.json`;
        document.body.appendChild(a);
        a.click();
        a.remove();
      } finally {
        URL.revokeObjectURL(url);
      }
      pushToast({
        variant: "success",
        title: t("worker.profile.exportTitle"),
        message: t("worker.profile.exportSuccess"),
      });
    } catch (error) {
      showMappedError(error);
    } finally {
      setExporting(false);
    }
  };

  const handleDeletionRequest = async () => {
    setDeleting(true);
    try {
      const req = await requestWorkerDeletion(deleteReason.trim() || undefined);
      setShowDeleteModal(false);
      setDeleteReason("");
      pushToast({
        variant: "info",
        title: t("worker.profile.deleteTitle"),
        message: t("worker.profile.deleteSubmitted", { status: req.status }),
      });
    } catch (error) {
      showMappedError(error);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Profile Form */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold text-slate-900">{t("worker.profile.title")}</h1>
            <p className="mt-1 text-sm text-slate-600">{t("worker.profile.subtitle")}</p>
          </div>
          {profile && (
            <StatusChip
              label={t("worker.profile.completionLabel", {
                pct: profile.completion_percentage,
              })}
              tone={profile.completion_percentage === 100 ? "success" : "info"}
            />
          )}
        </div>

        <form onSubmit={(e) => void handleProfileSave(e)} className="grid gap-4 sm:grid-cols-2">
          <div>
            <label
              htmlFor="profile-trade"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("worker.profile.trade")}
            </label>
            <input
              id="profile-trade"
              type="text"
              value={trade}
              onChange={(e) => setTrade(e.target.value)}
              placeholder={t("worker.profile.tradePlaceholder")}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
            />
          </div>

          <div>
            <label
              htmlFor="profile-years"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("worker.profile.yearsExperience")}
            </label>
            <input
              id="profile-years"
              type="number"
              min={0}
              max={80}
              step="0.5"
              value={yearsExperience}
              onChange={(e) => setYearsExperience(e.target.value)}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
            />
          </div>

          <div>
            <label
              htmlFor="profile-location"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("worker.profile.location")}
            </label>
            <input
              id="profile-location"
              type="text"
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              placeholder={t("worker.profile.locationPlaceholder")}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
            />
          </div>

          <div>
            <label
              htmlFor="profile-language"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("worker.profile.preferredLanguage")}
            </label>
            <select
              id="profile-language"
              value={preferredLanguage}
              onChange={(e) => setPreferredLanguage(e.target.value)}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-base"
            >
              <option value="en">{t("language.en")}</option>
              <option value="ta">{t("language.ta")}</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="profile-dob"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("worker.profile.dob")}
            </label>
            <input
              id="profile-dob"
              type="date"
              value={dob}
              onChange={(e) => setDob(e.target.value)}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
            />
          </div>

          <div>
            <label
              htmlFor="profile-gender"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("worker.profile.gender")}
            </label>
            <input
              id="profile-gender"
              type="text"
              value={gender}
              onChange={(e) => setGender(e.target.value)}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
            />
          </div>

          <div className="sm:col-span-2">
            <Button
              type="submit"
              disabled={updateProfile.isPending}
              icon={<Save className="h-5 w-5" />}
            >
              {t("worker.profile.saveProfile")}
            </Button>
          </div>
        </form>
      </section>

      {/* Consents Section */}
      <section
        id="consents"
        className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div className="mb-5 flex items-start gap-3">
          <Shield className="mt-1 h-6 w-6 shrink-0 text-brand-600" aria-hidden="true" />
          <div>
            <h2 className="text-xl font-bold text-slate-900">{t("worker.consents.title")}</h2>
            <p className="mt-1 text-sm text-slate-600">{t("worker.consents.subtitle")}</p>
          </div>
        </div>

        <div className="space-y-4">
          {CONSENT_TYPES.map((type) => {
            const record = currentConsents[type];
            const isGranted = record?.granted === true;
            const statusLabel = record
              ? isGranted
                ? t("worker.consents.granted")
                : t("worker.consents.revoked")
              : t("worker.consents.notSet");
            const tone = record ? (isGranted ? "success" : "warning") : "neutral";

            return (
              <div
                key={type}
                data-testid={`consent-card-${type}`}
                className="flex flex-col justify-between gap-4 rounded-xl border border-slate-200 p-4 sm:flex-row sm:items-center"
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-base font-bold text-slate-900">
                      {t(`worker.consents.types.${type}.title`)}
                    </h3>
                    <StatusChip label={statusLabel} tone={tone} />
                    <span className="text-xs font-medium text-slate-500">
                      {t("worker.consents.version", {
                        version: record?.version ?? CONSENT_VERSION,
                      })}
                    </span>
                  </div>
                  <p className="text-sm text-slate-700">
                    {t(`worker.consents.types.${type}.description`)}
                  </p>
                  {record?.created_at && (
                    <p className="text-xs text-slate-500">
                      {t("worker.consents.lastUpdated", {
                        date: new Date(record.created_at).toLocaleString(),
                      })}
                    </p>
                  )}
                </div>

                <div className="flex shrink-0 flex-wrap gap-2">
                  {isGranted ? (
                    <Button
                      variant="secondary"
                      disabled={postConsent.isPending}
                      onClick={() => void handleConsentToggle(type, false)}
                      aria-label={`${t("worker.consents.revokeBtn")} ${type}`}
                    >
                      {t("worker.consents.revokeBtn")}
                    </Button>
                  ) : (
                    <Button
                      variant="primary"
                      disabled={postConsent.isPending}
                      onClick={() => void handleConsentToggle(type, true)}
                      aria-label={`${t("worker.consents.grantBtn")} ${type}`}
                    >
                      {t("worker.consents.grantBtn")}
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Privacy Rights: Export & Deletion Request */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-xl font-bold text-slate-900">{t("worker.profile.privacyTitle")}</h2>

        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <div className="flex flex-col justify-between gap-3 rounded-xl border border-slate-200 p-4">
            <div>
              <h3 className="text-base font-bold text-slate-900">
                {t("worker.profile.exportTitle")}
              </h3>
              <p className="mt-1 text-sm text-slate-600">{t("worker.profile.exportDesc")}</p>
            </div>
            <Button
              variant="secondary"
              disabled={exporting}
              onClick={() => void handleExport()}
              icon={<Download className="h-5 w-5" />}
            >
              {t("worker.profile.exportBtn")}
            </Button>
          </div>

          <div className="flex flex-col justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50/40 p-4">
            <div>
              <h3 className="text-base font-bold text-rose-950">
                {t("worker.profile.deleteTitle")}
              </h3>
              <p className="mt-1 text-sm text-rose-900">{t("worker.profile.deleteDesc")}</p>
            </div>
            <Button
              variant="danger"
              onClick={() => setShowDeleteModal(true)}
              icon={<Trash2 className="h-5 w-5" />}
            >
              {t("worker.profile.deleteBtn")}
            </Button>
          </div>
        </div>
      </section>

      {/* Deletion Request Confirmation Dialog */}
      {showDeleteModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-modal-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
        >
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl">
            <h3 id="delete-modal-title" className="text-lg font-bold text-slate-900">
              {t("worker.profile.deleteConfirmTitle")}
            </h3>
            <p className="mt-2 text-sm text-slate-700">{t("worker.profile.deleteConfirmBody")}</p>

            <div className="mt-4">
              <label
                htmlFor="delete-reason"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("worker.profile.deleteReasonLabel")}
              </label>
              <textarea
                id="delete-reason"
                rows={3}
                value={deleteReason}
                onChange={(e) => setDeleteReason(e.target.value)}
                className="w-full rounded-xl border border-slate-300 p-3 text-base"
              />
            </div>

            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <Button variant="secondary" onClick={() => setShowDeleteModal(false)}>
                {t("common.cancel")}
              </Button>
              <Button
                variant="danger"
                disabled={deleting}
                onClick={() => void handleDeletionRequest()}
              >
                {t("worker.profile.deleteSubmit")}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
