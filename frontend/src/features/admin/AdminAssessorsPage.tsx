import { CalendarClock, CheckCircle2, ShieldCheck, UserCheck, XCircle } from "lucide-react";
import { FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { EmptyState, ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  useAddAvailabilityMutation,
  useAddCredentialMutation,
  useAdminAssessorsQuery,
  useAdminUsersQuery,
  useCreateAssessorMutation,
  useUpdateAssessorMutation,
  useVerifyCredentialMutation,
} from "./api";

export function AdminAssessorsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const assessorsQuery = useAdminAssessorsQuery();
  const assessorUsersQuery = useAdminUsersQuery({ role: "ASSESSOR" });

  const createMut = useCreateAssessorMutation();
  const updateMut = useUpdateAssessorMutation();
  const addCredMut = useAddCredentialMutation();
  const verifyCredMut = useVerifyCredentialMutation();
  const addAvailMut = useAddAvailabilityMutation();

  const [selectedUserId, setSelectedUserId] = useState("");
  const [tradesInput, setTradesInput] = useState("Tailoring, Apparel");
  const [regionInput, setRegionInput] = useState("");

  // Credential form per selected assessor
  const [credAssessorId, setCredAssessorId] = useState<number | null>(null);
  const [credName, setCredName] = useState("");
  const [credType, setCredType] = useState("ASSESSOR_CERT");
  const [credIssuer, setCredIssuer] = useState("");
  const [credFrom, setCredFrom] = useState("");
  const [credUntil, setCredUntil] = useState("");

  // Availability form per selected assessor
  const [availAssessorId, setAvailAssessorId] = useState<number | null>(null);
  const [availStart, setAvailStart] = useState("");
  const [availEnd, setAvailEnd] = useState("");

  const handleError = (err: unknown) => {
    const mapped = mapApiError(err);
    pushToast({
      variant: "error",
      title: t("common.errorTitle"),
      message: mapped.backendMessage || mapped.message,
      traceId: mapped.traceId,
      code: mapped.code,
      status: mapped.status,
    });
  };

  if (assessorsQuery.isLoading || assessorUsersQuery.isLoading) return <LoadingState />;
  if (assessorsQuery.error) {
    return (
      <ErrorState
        message={mapApiError(assessorsQuery.error).message}
        onRetry={() => void assessorsQuery.refetch()}
      />
    );
  }

  const assessors = assessorsQuery.data ?? [];
  const candidateUsers = (assessorUsersQuery.data ?? []).filter(
    (u) => u.assessor_profile_id === null && u.status === "ACTIVE",
  );

  const handleCreateProfile = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedUserId) return;
    try {
      await createMut.mutateAsync({
        user_id: Number(selectedUserId),
        trade_specialisations: tradesInput
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        region: regionInput.trim() || undefined,
      });
      pushToast({
        variant: "success",
        title: t("admin.assessors.title"),
        message: t("admin.assessors.createdMsg"),
      });
      setSelectedUserId("");
    } catch (err) {
      handleError(err);
    }
  };

  const handleAddCredential = async (e: FormEvent) => {
    e.preventDefault();
    if (!credAssessorId || !credFrom || !credUntil) return;
    try {
      await addCredMut.mutateAsync({
        assessorId: credAssessorId,
        name: credName.trim(),
        credential_type: credType.trim(),
        issuer: credIssuer.trim(),
        valid_from: new Date(credFrom).toISOString(),
        valid_until: new Date(credUntil).toISOString(),
      });
      pushToast({
        variant: "success",
        title: t("admin.assessors.credentialsTitle"),
        message: t("admin.assessors.credAddedMsg"),
      });
      setCredAssessorId(null);
      setCredName("");
      setCredType("ASSESSOR_CERT");
      setCredIssuer("");
    } catch (err) {
      handleError(err);
    }
  };

  const handleAddAvailability = async (e: FormEvent) => {
    e.preventDefault();
    if (!availAssessorId || !availStart || !availEnd) return;
    try {
      await addAvailMut.mutateAsync({
        assessorId: availAssessorId,
        start_at: new Date(availStart).toISOString(),
        end_at: new Date(availEnd).toISOString(),
      });
      pushToast({
        variant: "success",
        title: t("admin.assessors.availabilityTitle"),
        message: t("admin.assessors.availAddedMsg"),
      });
      setAvailAssessorId(null);
    } catch (err) {
      handleError(err);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <UserCheck className="h-6 w-6 text-brand-600" aria-hidden="true" />
          <span>{t("admin.assessors.title")}</span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">{t("admin.assessors.subtitle")}</p>

        <form
          onSubmit={(e) => void handleCreateProfile(e)}
          className="mt-5 grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 md:grid-cols-4"
        >
          <select
            aria-label={t("admin.assessors.selectUser")}
            required
            value={selectedUserId}
            onChange={(e) => setSelectedUserId(e.target.value)}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          >
            <option value="">{t("admin.assessors.selectUserPlaceholder")}</option>
            {candidateUsers.map((u) => (
              <option key={u.id} value={String(u.id)}>
                {u.name} ({u.email || u.mobile})
              </option>
            ))}
          </select>
          <input
            type="text"
            required
            aria-label={t("admin.assessors.tradesLabel")}
            value={tradesInput}
            onChange={(e) => setTradesInput(e.target.value)}
            placeholder="Tailoring, Apparel"
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          />
          <input
            type="text"
            aria-label={t("admin.assessors.regionLabel")}
            value={regionInput}
            onChange={(e) => setRegionInput(e.target.value)}
            placeholder={t("admin.assessors.regionPlaceholder")}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
          />
          <Button type="submit" variant="primary" disabled={!selectedUserId || createMut.isPending}>
            {t("admin.assessors.createProfileBtn")}
          </Button>
        </form>
      </section>

      {assessors.length === 0 ? (
        <EmptyState description={t("admin.assessors.empty")} />
      ) : (
        <div className="space-y-4">
          {assessors.map((a) => (
            <article
              key={a.id}
              className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-lg font-bold text-slate-900">{a.user_name}</h2>
                    <StatusChip
                      label={a.active ? "ACTIVE" : "INACTIVE"}
                      tone={a.active ? "success" : "neutral"}
                    />
                  </div>
                  <p className="mt-1 text-sm text-slate-600">
                    {t("admin.assessors.tradesLabel")}:{" "}
                    <span className="font-semibold text-slate-900">
                      {a.trade_specialisations.join(", ")}
                    </span>
                    {a.region && ` • ${a.region}`}
                  </p>
                </div>

                <Button
                  type="button"
                  variant={a.active ? "danger" : "secondary"}
                  disabled={updateMut.isPending}
                  onClick={async () => {
                    try {
                      await updateMut.mutateAsync({ assessorId: a.id, active: !a.active });
                    } catch (err) {
                      handleError(err);
                    }
                  }}
                  className="min-h-[40px] px-3 py-1.5 text-xs"
                >
                  {a.active ? t("admin.users.deactivateBtn") : t("admin.users.activateBtn")}
                </Button>
              </div>

              <div className="mt-4 grid gap-4 md:grid-cols-2">
                {/* Credentials */}
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
                      <ShieldCheck className="h-4 w-4 text-brand-600" aria-hidden="true" />
                      <span>{t("admin.assessors.credentialsTitle")}</span>
                    </h3>
                    <button
                      type="button"
                      onClick={() => setCredAssessorId(credAssessorId === a.id ? null : a.id)}
                      className="text-xs font-semibold text-brand-700 hover:underline"
                    >
                      {t("admin.assessors.addCredentialBtn")}
                    </button>
                  </div>

                  {credAssessorId === a.id && (
                    <form
                      onSubmit={(e) => void handleAddCredential(e)}
                      className="mt-3 space-y-2 rounded-lg border border-slate-200 bg-white p-3"
                    >
                      <input
                        type="text"
                        required
                        value={credName}
                        onChange={(e) => setCredName(e.target.value)}
                        placeholder={t("admin.assessors.credName")}
                        className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                      />
                      <input
                        type="text"
                        required
                        aria-label="Credential type"
                        value={credType}
                        onChange={(e) => setCredType(e.target.value)}
                        placeholder="ASSESSOR_CERT"
                        className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                      />
                      <input
                        type="text"
                        required
                        value={credIssuer}
                        onChange={(e) => setCredIssuer(e.target.value)}
                        placeholder={t("admin.assessors.credIssuer")}
                        className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                      />
                      <div className="grid grid-cols-2 gap-2">
                        <input
                          type="datetime-local"
                          required
                          aria-label="Valid from"
                          value={credFrom}
                          onChange={(e) => setCredFrom(e.target.value)}
                          className="rounded-lg border border-slate-300 px-2 py-1 text-xs"
                        />
                        <input
                          type="datetime-local"
                          required
                          aria-label="Valid until"
                          value={credUntil}
                          onChange={(e) => setCredUntil(e.target.value)}
                          className="rounded-lg border border-slate-300 px-2 py-1 text-xs"
                        />
                      </div>
                      <Button
                        type="submit"
                        variant="primary"
                        className="min-h-[36px] px-3 py-1 text-xs"
                      >
                        {t("admin.assessors.saveCredentialBtn")}
                      </Button>
                    </form>
                  )}

                  <ul className="mt-3 space-y-2 text-xs">
                    {a.credentials.length === 0 ? (
                      <li className="text-slate-500">{t("admin.assessors.noCredentials")}</li>
                    ) : (
                      a.credentials.map((c) => (
                        <li
                          key={c.id}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white p-2.5"
                        >
                          <div>
                            <p className="font-semibold text-slate-900">
                              {c.name} ({c.issuer})
                            </p>
                            <p className="text-slate-600">
                              {new Date(c.valid_from).toLocaleDateString()} –{" "}
                              {new Date(c.valid_until).toLocaleDateString()}
                            </p>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <StatusChip
                              label={c.status}
                              tone={
                                c.status === "VERIFIED"
                                  ? "success"
                                  : c.status === "REJECTED"
                                    ? "danger"
                                    : "warning"
                              }
                            />
                            {c.status !== "VERIFIED" && (
                              <button
                                type="button"
                                aria-label={`Verify ${c.name}`}
                                onClick={async () => {
                                  try {
                                    await verifyCredMut.mutateAsync({
                                      assessorId: a.id,
                                      credId: c.id,
                                      status: "VERIFIED",
                                    });
                                  } catch (err) {
                                    handleError(err);
                                  }
                                }}
                                className="rounded-lg bg-emerald-600 px-2 py-1 font-semibold text-white hover:bg-emerald-700"
                              >
                                <CheckCircle2 className="inline h-3.5 w-3.5" aria-hidden="true" />{" "}
                                {t("admin.assessors.verifyBtn")}
                              </button>
                            )}
                            {c.status === "PENDING" && (
                              <button
                                type="button"
                                aria-label={`Reject ${c.name}`}
                                onClick={async () => {
                                  try {
                                    await verifyCredMut.mutateAsync({
                                      assessorId: a.id,
                                      credId: c.id,
                                      status: "REJECTED",
                                    });
                                  } catch (err) {
                                    handleError(err);
                                  }
                                }}
                                className="rounded-lg bg-rose-600 px-2 py-1 font-semibold text-white hover:bg-rose-700"
                              >
                                <XCircle className="inline h-3.5 w-3.5" aria-hidden="true" />
                              </button>
                            )}
                          </div>
                        </li>
                      ))
                    )}
                  </ul>
                </div>

                {/* Availability */}
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
                      <CalendarClock className="h-4 w-4 text-brand-600" aria-hidden="true" />
                      <span>{t("admin.assessors.availabilityTitle")}</span>
                    </h3>
                    <button
                      type="button"
                      onClick={() => setAvailAssessorId(availAssessorId === a.id ? null : a.id)}
                      className="text-xs font-semibold text-brand-700 hover:underline"
                    >
                      {t("admin.assessors.addAvailabilityBtn")}
                    </button>
                  </div>

                  {availAssessorId === a.id && (
                    <form
                      onSubmit={(e) => void handleAddAvailability(e)}
                      className="mt-3 space-y-2 rounded-lg border border-slate-200 bg-white p-3"
                    >
                      <div className="grid grid-cols-2 gap-2">
                        <input
                          type="datetime-local"
                          required
                          aria-label="Availability start"
                          value={availStart}
                          onChange={(e) => setAvailStart(e.target.value)}
                          className="rounded-lg border border-slate-300 px-2 py-1 text-xs"
                        />
                        <input
                          type="datetime-local"
                          required
                          aria-label="Availability end"
                          value={availEnd}
                          onChange={(e) => setAvailEnd(e.target.value)}
                          className="rounded-lg border border-slate-300 px-2 py-1 text-xs"
                        />
                      </div>
                      <Button
                        type="submit"
                        variant="primary"
                        className="min-h-[36px] px-3 py-1 text-xs"
                      >
                        {t("admin.assessors.saveAvailBtn")}
                      </Button>
                    </form>
                  )}

                  <ul className="mt-3 space-y-1.5 text-xs">
                    {a.availability_slots.length === 0 ? (
                      <li className="text-slate-500">{t("admin.assessors.noAvailability")}</li>
                    ) : (
                      a.availability_slots.map((slot) => (
                        <li
                          key={slot.id}
                          className="rounded-lg border border-slate-200 bg-white p-2 text-slate-700"
                        >
                          {new Date(slot.start_at).toLocaleString()} →{" "}
                          {new Date(slot.end_at).toLocaleString()}
                        </li>
                      ))
                    )}
                  </ul>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
