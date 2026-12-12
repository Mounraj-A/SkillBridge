import { FormEvent, useEffect, useState } from "react";
import { LogIn, WifiOff } from "lucide-react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { listConfiguredVaultUserIds } from "../offline/offlineScoringService";
import { AuthLayout } from "./AuthLayout";
import { fetchMeRequest, loginRequest } from "./api";
import { roleHomePath, useAuthStore } from "./store";

export function LoginPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const pushToast = useToastStore((s) => s.pushToast);
  const { accessToken, user, setSession, setUser } = useAuthStore();

  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [errors, setErrors] = useState<{ identifier?: string; password?: string }>({});
  const [submitting, setSubmitting] = useState(false);
  const [hasOfflineVault, setHasOfflineVault] = useState(false);

  useEffect(() => {
    let active = true;
    void listConfiguredVaultUserIds()
      .then((ids) => {
        if (active) setHasOfflineVault(ids.length > 0);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  if (accessToken && user) {
    return <Navigate to={roleHomePath(user.role)} replace />;
  }

  const validate = (): boolean => {
    const nextErrors: { identifier?: string; password?: string } = {};
    if (!identifier.trim()) {
      nextErrors.identifier = t("auth.validation.identifierRequired");
    }
    if (!password) {
      nextErrors.password = t("auth.validation.passwordRequired");
    } else if (password.length < 8) {
      nextErrors.password = t("auth.validation.passwordMin");
    }
    setErrors(nextErrors);
    return Object.keys(nextErrors).length === 0;
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!validate()) {
      return;
    }

    setSubmitting(true);
    try {
      const data = await loginRequest({
        identifier: identifier.trim(),
        password,
        ...(totpCode.trim() ? { totp_code: totpCode.trim() } : {}),
      });
      setSession({
        accessToken: data.access_token,
        refreshToken: data.refresh_token,
        user: data.user,
      });
      try {
        const verifiedMe = await fetchMeRequest();
        setUser(verifiedMe);
        navigate(roleHomePath(verifiedMe.role), { replace: true });
      } catch {
        navigate(roleHomePath(data.user.role), { replace: true });
      }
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
        <h2 className="text-2xl font-bold text-slate-900">{t("auth.loginTitle")}</h2>
        <p className="mt-1 text-sm text-slate-600">{t("auth.loginSubtitle")}</p>
      </div>

      <form onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-4">
        <div>
          <label
            htmlFor="login-identifier"
            className="mb-1.5 block text-sm font-semibold text-slate-800"
          >
            {t("auth.identifier")}
          </label>
          <input
            id="login-identifier"
            type="text"
            autoComplete="username"
            value={identifier}
            onChange={(e) => setIdentifier(e.target.value)}
            placeholder={t("auth.identifierPlaceholder")}
            aria-invalid={Boolean(errors.identifier)}
            aria-describedby={errors.identifier ? "login-identifier-error" : undefined}
            className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base text-slate-900"
          />
          {errors.identifier && (
            <p id="login-identifier-error" role="alert" className="mt-1 text-sm font-medium text-rose-700">
              {errors.identifier}
            </p>
          )}
        </div>

        <div>
          <label
            htmlFor="login-password"
            className="mb-1.5 block text-sm font-semibold text-slate-800"
          >
            {t("auth.password")}
          </label>
          <input
            id="login-password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-invalid={Boolean(errors.password)}
            aria-describedby={errors.password ? "login-password-error" : undefined}
            className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base text-slate-900"
          />
          {errors.password && (
            <p id="login-password-error" role="alert" className="mt-1 text-sm font-medium text-rose-700">
              {errors.password}
            </p>
          )}
        </div>

        <div>
          <label
            htmlFor="login-totp"
            className="mb-1.5 block text-sm font-semibold text-slate-800"
          >
            {t("auth.totpCode")}
          </label>
          <input
            id="login-totp"
            type="text"
            inputMode="numeric"
            value={totpCode}
            onChange={(e) => setTotpCode(e.target.value)}
            placeholder={t("auth.totpPlaceholder")}
            className="min-h-[48px] w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-base text-slate-900"
          />
        </div>

        <Button
          type="submit"
          fullWidth
          disabled={submitting}
          icon={<LogIn className="h-5 w-5" />}
        >
          {submitting ? t("auth.signingIn") : t("auth.signIn")}
        </Button>
      </form>

      <div className="mt-6 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-4 text-sm">
        <Link to="/forgot-password" className="font-semibold text-brand-700 hover:underline">
          {t("auth.forgotPassword")}
        </Link>
        <div className="text-slate-600">
          {t("auth.noAccount")}{" "}
          <Link to="/register" className="font-semibold text-brand-700 hover:underline">
            {t("auth.createAccount")}
          </Link>
        </div>
      </div>

      {hasOfflineVault && (
        <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-medium">
              <WifiOff className="h-4 w-4 text-amber-700" aria-hidden="true" />
              {t("offline.fallback.loginHint")}
            </span>
            <Link
              to="/offline"
              className="font-semibold text-brand-700 underline hover:text-brand-800"
            >
              {t("offline.fallback.openOfflineAssessments")}
            </Link>
          </div>
        </div>
      )}
    </AuthLayout>
  );
}
