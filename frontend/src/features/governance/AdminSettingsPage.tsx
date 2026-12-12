import { Lock, Settings } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import { useSystemSettingsQuery, useUpdateSystemSettingMutation } from "./api";

export function AdminSettingsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const query = useSystemSettingsQuery();
  const updateMut = useUpdateSystemSettingMutation();
  const [draftValues, setDraftValues] = useState<Record<string, string>>({});
  const [reasons, setReasons] = useState<Record<string, string>>({});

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

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
          <Settings className="h-6 w-6 text-brand-600" aria-hidden="true" />
          {t("governance.settings.title")}
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          {t("governance.settings.subtitle")}
        </p>

        <div className="mt-4 flex items-center gap-2 rounded-xl border border-blue-200 bg-blue-50 p-3 text-xs font-medium text-blue-900">
          <Lock className="h-4 w-4 shrink-0" aria-hidden="true" />
          {query.data.security_notice}
        </div>
      </section>

      <div className="space-y-3">
        {query.data.settings.map((item) => {
          const curVal = draftValues[item.key] ?? String(item.value);
          return (
            <article
              key={item.key}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="font-mono text-sm font-bold text-slate-900">
                      {item.key}
                    </h2>
                    {item.security_sensitive && (
                      <StatusChip label="Security / Reason required" tone="warning" />
                    )}
                    {item.hard_min !== null && (
                      <span className="text-xs text-slate-500">
                        Bounds: {item.hard_min} .. {item.hard_max}
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-xs text-slate-600">{item.description}</p>
                </div>
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-2">
                <input
                  type={item.value_type === "int" ? "number" : "text"}
                  min={item.hard_min ?? undefined}
                  max={item.hard_max ?? undefined}
                  aria-label={`Value for ${item.key}`}
                  value={curVal}
                  onChange={(e) =>
                    setDraftValues((prev) => ({
                      ...prev,
                      [item.key]: e.target.value,
                    }))
                  }
                  className="min-h-[44px] w-44 rounded-lg border border-slate-300 px-3 text-sm"
                />
                <input
                  type="text"
                  aria-label={`Change reason for ${item.key}`}
                  placeholder={
                    item.security_sensitive
                      ? "Reason required (>= 5 chars)"
                      : "Optional audit note"
                  }
                  value={reasons[item.key] ?? ""}
                  onChange={(e) =>
                    setReasons((prev) => ({ ...prev, [item.key]: e.target.value }))
                  }
                  className="min-h-[44px] flex-1 rounded-lg border border-slate-300 px-3 text-sm"
                />
                <Button
                  disabled={updateMut.isPending}
                  onClick={async () => {
                    try {
                      await updateMut.mutateAsync({
                        key: item.key,
                        value:
                          item.value_type === "int" ? Number(curVal) : curVal,
                        reason: reasons[item.key] || undefined,
                      });
                      pushToast({
                        variant: "success",
                        title: "Setting updated",
                        message: `${item.key} saved.`,
                      });
                    } catch (err) {
                      const mapped = mapApiError(err);
                      pushToast({
                        variant: "error",
                        title: t("common.errorTitle"),
                        message: mapped.backendMessage || mapped.message,
                      });
                    }
                  }}
                  className="min-h-[44px]"
                >
                  Save
                </Button>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}
