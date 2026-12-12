import { ChangeEvent, FormEvent, useState } from "react";
import { Edit3, FileText, Plus, Save, Send, Sparkles, Upload } from "lucide-react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { StatusChip } from "../../components/StatusChip";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  DocumentType,
  WorkExperience,
  useConsentsQuery,
  useCreateExperienceMutation,
  useDocumentsQuery,
  useExperiencesQuery,
  useUpdateExperienceMutation,
  useUploadDocumentMutation,
} from "./api";
import { VoiceInputRecorder } from "./VoiceInputRecorder";

const MAX_DOC_BYTES = 20 * 1024 * 1024;
const ALLOWED_DOC_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png", ".docx"];
const DOC_TYPES: DocumentType[] = [
  "CERTIFICATE",
  "EMPLOYER_LETTER",
  "WORK_SAMPLE",
  "ID_DOC",
  "OTHER",
];

export function WorkerExperiencePage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const experiencesQuery = useExperiencesQuery();
  const documentsQuery = useDocumentsQuery();
  const consentsQuery = useConsentsQuery();

  const createExp = useCreateExperienceMutation();
  const updateExp = useUpdateExperienceMutation();
  const uploadDoc = useUploadDocumentMutation();

  const [editingExp, setEditingExp] = useState<WorkExperience | null>(null);
  const [trade, setTrade] = useState("");
  const [roleTitle, setRoleTitle] = useState("");
  const [employerName, setEmployerName] = useState("");
  const [yearsExperience, setYearsExperience] = useState("");
  const [dailyActivities, setDailyActivities] = useState("");
  const [originalDescription, setOriginalDescription] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const [docType, setDocType] = useState<DocumentType>("CERTIFICATE");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);

  const resetForm = () => {
    setEditingExp(null);
    setTrade("");
    setRoleTitle("");
    setEmployerName("");
    setYearsExperience("");
    setDailyActivities("");
    setOriginalDescription("");
    setFormError(null);
  };

  const startEdit = (exp: WorkExperience) => {
    setEditingExp(exp);
    setTrade(exp.trade ?? "");
    setRoleTitle(exp.role_title ?? "");
    setEmployerName(exp.employer_name ?? "");
    setYearsExperience(exp.years_experience !== null ? String(exp.years_experience) : "");
    setDailyActivities(exp.daily_activities ?? "");
    setOriginalDescription(exp.original_description);
    setFormError(null);
  };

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

  const handleSaveExperience = async (status: "DRAFT" | "SUBMITTED") => {
    setFormError(null);
    if (!editingExp && !originalDescription.trim()) {
      setFormError(t("worker.experience.validation.descriptionRequired"));
      return;
    }

    try {
      if (editingExp) {
        await updateExp.mutateAsync({
          expId: editingExp.id,
          payload: {
            trade: trade.trim() || null,
            role_title: roleTitle.trim() || null,
            employer_name: employerName.trim() || null,
            years_experience: yearsExperience !== "" ? Number(yearsExperience) : null,
            daily_activities: dailyActivities.trim() || null,
            status,
          },
        });
      } else {
        await createExp.mutateAsync({
          trade: trade.trim() || null,
          role_title: roleTitle.trim() || null,
          employer_name: employerName.trim() || null,
          years_experience: yearsExperience !== "" ? Number(yearsExperience) : null,
          daily_activities: dailyActivities.trim() || null,
          // Preserve free-text original description untouched (no trimming/rewriting).
          original_description: originalDescription,
          status,
        });
      }

      pushToast({
        variant: "success",
        title: t("worker.experience.title"),
        message: t("worker.experience.saved"),
      });
      resetForm();
    } catch (error) {
      showMappedError(error);
    }
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    setFileError(null);
    const file = e.target.files?.[0] ?? null;
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const lowerName = file.name.toLowerCase();
    const hasAllowedExt = ALLOWED_DOC_EXTENSIONS.some((ext) => lowerName.endsWith(ext));
    if (!hasAllowedExt) {
      setFileError(t("worker.experience.invalidFileType"));
      setSelectedFile(null);
      return;
    }
    if (file.size > MAX_DOC_BYTES) {
      setFileError(t("worker.experience.fileTooLarge"));
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
  };

  const handleUploadSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedFile) return;
    setFileError(null);
    try {
      await uploadDoc.mutateAsync({ file: selectedFile, docType });
      setSelectedFile(null);
      pushToast({
        variant: "success",
        title: t("worker.experience.documentsTitle"),
        message: t("worker.experience.uploadSuccess"),
      });
    } catch (error) {
      showMappedError(error);
    }
  };

  if (experiencesQuery.isLoading || documentsQuery.isLoading || consentsQuery.isLoading) {
    return <LoadingState />;
  }

  const err = experiencesQuery.error ?? documentsQuery.error ?? consentsQuery.error;
  if (err) {
    const mapped = mapApiError(err);
    return (
      <ErrorState
        message={mapped.message}
        onRetry={() => {
          void experiencesQuery.refetch();
          void documentsQuery.refetch();
          void consentsQuery.refetch();
        }}
      />
    );
  }

  const experiences = experiencesQuery.data ?? [];
  const documents = documentsQuery.data ?? [];
  const currentConsents = consentsQuery.data?.current ?? {};
  const hasMediaConsent = currentConsents.MEDIA?.granted === true;
  const hasAiConsent = currentConsents.AI?.granted === true;

  return (
    <div className="space-y-6">
      {/* Experience Form */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-5 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-2xl font-bold text-slate-900">{t("worker.experience.title")}</h1>
            <p className="mt-1 text-sm text-slate-600">{t("worker.experience.subtitle")}</p>
          </div>
          {editingExp && (
            <Button variant="ghost" onClick={resetForm} icon={<Plus className="h-4 w-4" />}>
              {t("worker.experience.newEntry")}
            </Button>
          )}
        </div>

        {!editingExp && (
          <div className="mb-5">
            <VoiceInputRecorder
              hasMediaConsent={hasMediaConsent}
              hasAiConsent={hasAiConsent}
              onUseTranscript={(text) => setOriginalDescription(text)}
            />
          </div>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleSaveExperience(editingExp ? editingExp.status : "SUBMITTED");
          }}
          noValidate
          className="space-y-4"
        >
          {editingExp && (
            <p className="text-sm font-bold text-brand-700">
              {t("worker.experience.editingEntry", { id: editingExp.id })}
            </p>
          )}

          {formError && (
            <p
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm font-medium text-rose-800"
            >
              {formError}
            </p>
          )}

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="exp-trade"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("worker.experience.trade")}
              </label>
              <input
                id="exp-trade"
                type="text"
                value={trade}
                onChange={(e) => setTrade(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
              />
            </div>

            <div>
              <label
                htmlFor="exp-role"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("worker.experience.roleTitle")}
              </label>
              <input
                id="exp-role"
                type="text"
                value={roleTitle}
                onChange={(e) => setRoleTitle(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
              />
            </div>

            <div>
              <label
                htmlFor="exp-employer"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("worker.experience.employerName")}
              </label>
              <input
                id="exp-employer"
                type="text"
                value={employerName}
                onChange={(e) => setEmployerName(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
              />
            </div>

            <div>
              <label
                htmlFor="exp-years"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("worker.experience.yearsExperience")}
              </label>
              <input
                id="exp-years"
                type="number"
                min={0}
                max={80}
                step="0.5"
                value={yearsExperience}
                onChange={(e) => setYearsExperience(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="exp-activities"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("worker.experience.dailyActivities")}
            </label>
            <textarea
              id="exp-activities"
              rows={2}
              value={dailyActivities}
              onChange={(e) => setDailyActivities(e.target.value)}
              className="w-full rounded-xl border border-slate-300 p-3 text-base"
            />
          </div>

          <div>
            <label
              htmlFor="exp-original-description"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("worker.experience.originalDescription")}
            </label>
            <textarea
              id="exp-original-description"
              rows={4}
              value={originalDescription}
              readOnly={Boolean(editingExp)}
              onChange={(e) => setOriginalDescription(e.target.value)}
              className={`w-full rounded-xl border border-slate-300 p-3 text-base ${
                editingExp ? "bg-slate-100 text-slate-700" : "bg-white"
              }`}
            />
            {editingExp && (
              <p className="mt-1 text-xs text-slate-500">
                {t("worker.experience.originalImmutableNote")}
              </p>
            )}
          </div>

          <div className="flex flex-wrap gap-3">
            <Button
              type="button"
              variant="secondary"
              disabled={createExp.isPending || updateExp.isPending}
              onClick={() => void handleSaveExperience("DRAFT")}
              icon={<Save className="h-5 w-5" />}
            >
              {t("worker.experience.saveDraft")}
            </Button>

            <Button
              type="button"
              variant="primary"
              disabled={createExp.isPending || updateExp.isPending}
              onClick={() => void handleSaveExperience("SUBMITTED")}
              icon={<Send className="h-5 w-5" />}
            >
              {editingExp ? t("worker.experience.submit") : t("worker.experience.submit")}
            </Button>
          </div>
        </form>
      </section>

      {/* Saved Experiences List */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="mb-4 text-xl font-bold text-slate-900">
          {t("worker.dashboard.experienceStatus")}
        </h2>
        {experiences.length === 0 ? (
          <EmptyState description={t("worker.experience.empty")} />
        ) : (
          <div className="space-y-3">
            {experiences.map((exp) => (
              <article
                key={exp.id}
                className="rounded-xl border border-slate-200 p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-base font-bold text-slate-900">
                      {exp.role_title || exp.trade || `Experience #${exp.id}`}
                    </h3>
                    {exp.employer_name && (
                      <p className="text-sm text-slate-600">{exp.employer_name}</p>
                    )}
                  </div>
                  <StatusChip
                    label={t(`worker.experience.status.${exp.status}`)}
                    tone={exp.status === "SUBMITTED" ? "success" : "warning"}
                  />
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm text-slate-800">
                  {exp.original_description}
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Button
                    variant="secondary"
                    onClick={() => startEdit(exp)}
                    icon={<Edit3 className="h-4 w-4" />}
                  >
                    {t("worker.experience.editingEntry", { id: exp.id })}
                  </Button>
                  <Link
                    to={`/worker/skills?experienceId=${exp.id}`}
                    className="inline-flex min-h-[48px] items-center gap-2 rounded-xl border border-brand-600 px-4 py-2 text-sm font-semibold text-brand-700 hover:bg-brand-50"
                  >
                    <Sparkles className="h-4 w-4" aria-hidden="true" />
                    <span>{t("worker.experience.extractFromThis")}</span>
                  </Link>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {/* Supporting Document Upload */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-xl font-bold text-slate-900">
          {t("worker.experience.documentsTitle")}
        </h2>
        <p className="mt-1 text-sm text-slate-600">{t("worker.experience.documentsLimits")}</p>

        <form onSubmit={(e) => void handleUploadSubmit(e)} className="mt-4 space-y-4">
          {fileError && (
            <p role="alert" className="rounded-xl bg-rose-50 p-3 text-sm font-medium text-rose-800">
              {fileError}
            </p>
          )}

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="doc-type-select"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("worker.experience.docType")}
              </label>
              <select
                id="doc-type-select"
                value={docType}
                onChange={(e) => setDocType(e.target.value as DocumentType)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-base"
              >
                {DOC_TYPES.map((dt) => (
                  <option key={dt} value={dt}>
                    {t(`worker.experience.docTypes.${dt}`)}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="doc-file-input"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("worker.experience.selectFile")}
              </label>
              <input
                id="doc-file-input"
                type="file"
                accept=".pdf,.jpg,.jpeg,.png,.docx"
                onChange={handleFileChange}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 bg-white p-2 text-sm"
              />
            </div>
          </div>

          <Button
            type="submit"
            disabled={!selectedFile || uploadDoc.isPending}
            icon={<Upload className="h-5 w-5" />}
          >
            {t("worker.experience.uploadBtn")}
          </Button>
        </form>

        <div className="mt-6">
          {documents.length === 0 ? (
            <EmptyState description={t("worker.experience.noDocs")} />
          ) : (
            <ul className="space-y-2">
              {documents.map((doc) => (
                <li
                  key={doc.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3 text-sm"
                >
                  <div className="flex items-center gap-2">
                    <FileText className="h-5 w-5 text-brand-600" aria-hidden="true" />
                    <span className="font-semibold text-slate-900">{doc.original_filename}</span>
                  </div>
                  <div className="flex items-center gap-2 text-xs text-slate-600">
                    <StatusChip label={doc.doc_type} tone="neutral" />
                    <span>{Math.max(1, Math.round(doc.size_bytes / 1024))} KB</span>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </div>
  );
}
