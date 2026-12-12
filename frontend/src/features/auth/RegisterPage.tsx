import { FormEvent, useState } from "react";
import { CheckCircle2, UserPlus } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { AuthLayout } from "./AuthLayout";
import { registerWorkerRequest, sendOtpRequest, verifyOtpRequest } from "./api";

export function RegisterPage() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const pushToast = useToastStore((s) => s.pushToast);

  const [step, setStep] = useState<"FORM" | "OTP">("FORM");
  const [name, setName] = useState("");
  const [mobile, setMobile] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [language, setLanguage] = useState(i18n.language === "ta" ? "ta" : "en");
  const [consentData, setConsentData] = useState(false);

  const [otpTarget, setOtpTarget] = useState("");
  const [otpCode, setOtpCode] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleRegister = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (!name.trim()) {
      setFormError(t("auth.validation.nameRequired"));
      return;
    }
    if (!mobile.trim() && !email.trim()) {
      setFormError(t("auth.validation.contactRequired"));
      return;
    }
    if (password.length < 8) {
      setFormError(t("auth.validation.passwordMin"));
      return;
    }
    if (!consentData) {
      setFormError(t("auth.validation.consentRequired"));
      return;
    }

    setSubmitting(true);
    try {
      const data = await registerWorkerRequest({
        name: name.trim(),
        ...(mobile.trim() ? { mobile: mobile.trim() } : {}),
        ...(email.trim() ? { email: email.trim() } : {}),
        password,
        language,
        consent_data: true,
        consent_version: "1.0",
      });
      setOtpTarget(data.otp_sent_to);
      setStep("OTP");
      pushToast({
        variant: "success",
        title: t("auth.otpTitle"),
        message: data.message,
      });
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

  const handleVerifyOtp = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    if (!otpCode.trim()) {
      setFormError(t("auth.validation.otpRequired"));
      return;
    }

    setSubmitting(true);
    try {
      await verifyOtpRequest({
        target: otpTarget,
        purpose: "REGISTER_VERIFY",
        code: otpCode.trim(),
      });
      pushToast({
        variant: "success",
        title: t("auth.verifyOtp"),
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

  const handleResendOtp = async () => {
    try {
      await sendOtpRequest({ target: otpTarget, purpose: "REGISTER_VERIFY" });
      pushToast({
        variant: "info",
        title: t("auth.resendOtp"),
        message: t("auth.otpSubtitle", { target: otpTarget }),
      });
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
    }
  };

  return (
    <AuthLayout>
      {step === "FORM" ? (
        <>
          <div className="mb-6">
            <h2 className="text-2xl font-bold text-slate-900">{t("auth.registerTitle")}</h2>
            <p className="mt-1 text-sm text-slate-600">{t("auth.registerSubtitle")}</p>
          </div>

          <form onSubmit={(e) => void handleRegister(e)} noValidate className="space-y-4">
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
                htmlFor="reg-name"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("auth.fullName")}
              </label>
              <input
                id="reg-name"
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
              />
            </div>

            <div>
              <label
                htmlFor="reg-mobile"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("auth.mobile")}
              </label>
              <input
                id="reg-mobile"
                type="tel"
                value={mobile}
                onChange={(e) => setMobile(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
              />
            </div>

            <div>
              <label
                htmlFor="reg-email"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("auth.emailOptional")}
              </label>
              <input
                id="reg-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
              />
            </div>

            <div>
              <label
                htmlFor="reg-password"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("auth.password")}
              </label>
              <input
                id="reg-password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base"
              />
            </div>

            <div>
              <label
                htmlFor="reg-lang"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("auth.preferredLanguage")}
              </label>
              <select
                id="reg-lang"
                value={language}
                onChange={(e) => setLanguage(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-base"
              >
                <option value="en">{t("language.en")}</option>
                <option value="ta">{t("language.ta")}</option>
              </select>
            </div>

            <label className="flex items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm text-slate-800">
              <input
                type="checkbox"
                checked={consentData}
                onChange={(e) => setConsentData(e.target.checked)}
                className="mt-1 h-5 w-5 rounded border-slate-300 text-brand-600"
              />
              <span>{t("auth.consentLabel")}</span>
            </label>

            <Button
              type="submit"
              fullWidth
              disabled={submitting}
              icon={<UserPlus className="h-5 w-5" />}
            >
              {t("auth.registerSubmit")}
            </Button>
          </form>
        </>
      ) : (
        <>
          <div className="mb-6">
            <h2 className="text-2xl font-bold text-slate-900">{t("auth.otpTitle")}</h2>
            <p className="mt-1 text-sm text-slate-600">
              {t("auth.otpSubtitle", { target: otpTarget })}
            </p>
          </div>

          <form onSubmit={(e) => void handleVerifyOtp(e)} noValidate className="space-y-4">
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
                htmlFor="reg-otp-code"
                className="mb-1.5 block text-sm font-semibold text-slate-800"
              >
                {t("auth.otpCode")}
              </label>
              <input
                id="reg-otp-code"
                type="text"
                inputMode="numeric"
                value={otpCode}
                onChange={(e) => setOtpCode(e.target.value)}
                className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-center text-xl tracking-widest"
              />
            </div>

            <Button
              type="submit"
              fullWidth
              disabled={submitting}
              icon={<CheckCircle2 className="h-5 w-5" />}
            >
              {t("auth.verifyOtp")}
            </Button>

            <Button
              type="button"
              variant="secondary"
              fullWidth
              onClick={() => void handleResendOtp()}
            >
              {t("auth.resendOtp")}
            </Button>
          </form>
        </>
      )}

      <div className="mt-6 border-t border-slate-200 pt-4 text-center text-sm">
        <Link to="/login" className="font-semibold text-brand-700 hover:underline">
          {t("auth.backToLogin")}
        </Link>
      </div>
    </AuthLayout>
  );
}
