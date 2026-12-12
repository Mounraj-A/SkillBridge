import { FormEvent, useState } from "react";
import { KeyRound } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { AuthLayout } from "./AuthLayout";
import { forgotPasswordRequest, resetPasswordRequest } from "./api";

export function ForgotResetPasswordPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const pushToast = useToastStore((s) => s.pushToast);

  const [step, setStep] = useState<"FORGOT" | "RESET">("FORGOT");
  const [identifier, setIdentifier] = useState("");
  const [code, setCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSendCode = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    if (!identifier.trim()) {
      setFormError(t("auth.validation.identifierRequired"));
      return;
    }

    setSubmitting(true);
    try {
      const msg = await forgotPasswordRequest(identifier.trim());
      pushToast({ variant: "info", title: t("auth.forgotTitle"), message: msg });
      setStep("RESET");
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleReset = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    if (!code.trim()) {
      setFormError(t("auth.validation.otpRequired"));
      return;
    }
    if (newPassword.length < 8) {
      setFormError(t("auth.validation.passwordMin"));
      return;
    }

    setSubmitting(true);
    try {
      await resetPasswordRequest({
        identifier: identifier.trim(),
        code: code.trim(),
        new_password: newPassword,
      });
      pushToast({
        variant: "success",
        title: t("auth.confirmReset"),
        message: t("auth.loginSubtitle"),
      });
      navigate("/login", { replace: true });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.message,
        traceId: mapped.traceId,
        code: mapped.code,
        status: mapped.status,
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout>
      <div className="mb-6">
        <h2 className="text-2xl font-bold text-slate-900">{t("auth.forgotTitle")}</h2>
        <p className="mt-1 text-sm text-slate-600">{t("auth.forgotSubtitle")}</p>
      </div>

      {step === "FORGOT" ? (
        <form onSubmit={(e) => void handleSendCode(e)} noValidate className="space-y-4">
          {formError && (
            <p
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm font-medium text-rose-800"
            >
              {formError}
            </p>
          )}

          <div>
            <label
              htmlFor="forgot-identifier"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("auth.identifier")}
            </label>
            <input
              id="forgot-identifier"
              type="text"
              value={identifier}
              onChange={(e) => setIdentifier(e.target.value)}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
            />
          </div>

          <Button
            type="submit"
            fullWidth
            disabled={submitting}
            icon={<KeyRound className="h-5 w-5" />}
          >
            {t("auth.sendResetCode")}
          </Button>
        </form>
      ) : (
        <form onSubmit={(e) => void handleReset(e)} noValidate className="space-y-4">
          {formError && (
            <p
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm font-medium text-rose-800"
            >
              {formError}
            </p>
          )}

          <div>
            <label
              htmlFor="reset-code"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("auth.resetCode")}
            </label>
            <input
              id="reset-code"
              type="text"
              inputMode="numeric"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
            />
          </div>

          <div>
            <label
              htmlFor="reset-password"
              className="mb-1.5 block text-sm font-semibold text-slate-800"
            >
              {t("auth.newPassword")}
            </label>
            <input
              id="reset-password"
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
            />
          </div>

          <Button
            type="submit"
            fullWidth
            disabled={submitting}
            icon={<KeyRound className="h-5 w-5" />}
          >
            {t("auth.confirmReset")}
          </Button>
        </form>
      )}

      <div className="mt-6 border-t border-slate-200 pt-4 text-center text-sm">
        <Link to="/login" className="font-semibold text-brand-700 hover:underline">
          {t("auth.backToLogin")}
        </Link>
      </div>
    </AuthLayout>
  );
}
