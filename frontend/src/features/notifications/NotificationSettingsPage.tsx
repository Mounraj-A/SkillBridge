import { AlertTriangle, CheckCircle2, Lock, MailCheck, Send, Settings } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../../components/Button";
import { ErrorState, LoadingState } from "../../components/StateViews";
import { StatusChip } from "../../components/StatusChip";
import { useToastStore } from "../../components/toastStore";
import { mapApiError } from "../../services/errorMapper";
import {
  ChannelPreferenceItem,
  ContactType,
  ExternalChannelName,
  useConfirmContactCodeMutation,
  useNotificationPreferencesQuery,
  useSendContactCodeMutation,
  useSendTestNotificationMutation,
  useUpdateNotificationPreferencesMutation,
} from "./api";

const COMMON_TIMEZONES = [
  "Asia/Kolkata",
  "UTC",
  "Asia/Colombo",
  "Asia/Singapore",
  "Europe/London",
];

export function NotificationSettingsPage() {
  const { t } = useTranslation();
  const pushToast = useToastStore((s) => s.pushToast);

  const prefsQuery = useNotificationPreferencesQuery();
  const updatePrefs = useUpdateNotificationPreferencesMutation();
  const sendCode = useSendContactCodeMutation();
  const confirmCode = useConfirmContactCodeMutation();
  const sendTest = useSendTestNotificationMutation();

  const [quietStart, setQuietStart] = useState("21:00");
  const [quietEnd, setQuietEnd] = useState("07:00");
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [mutedEvents, setMutedEvents] = useState<string[]>([]);
  const [channelMap, setChannelMap] = useState<Record<ExternalChannelName, boolean>>({
    EMAIL: false,
    SMS: false,
    WHATSAPP: false,
    PUSH: false,
  });

  // Per-channel verification state
  const [verifyTargetType, setVerifyTargetType] = useState<ContactType>("EMAIL");
  const [verifyValue, setVerifyValue] = useState("");
  const [verifyCode, setVerifyCode] = useState("");
  const [codeSentMasked, setCodeSentMasked] = useState<string | null>(null);

  useEffect(() => {
    const d = prefsQuery.data;
    if (!d) return;
    setQuietStart(d.quiet_start);
    setQuietEnd(d.quiet_end);
    setTimezone(d.timezone);
    setMutedEvents(d.muted_event_types);
    const nextMap: Record<ExternalChannelName, boolean> = {
      EMAIL: false,
      SMS: false,
      WHATSAPP: false,
      PUSH: false,
    };
    for (const ch of d.channels) {
      nextMap[ch.channel] = ch.opted_in;
    }
    setChannelMap(nextMap);
  }, [prefsQuery.data]);

  if (prefsQuery.isLoading) return <LoadingState />;
  if (prefsQuery.error || !prefsQuery.data) {
    const mapped = prefsQuery.error ? mapApiError(prefsQuery.error) : null;
    return (
      <ErrorState
        message={mapped?.backendMessage || mapped?.message || t("common.errorTitle")}
        onRetry={() => void prefsQuery.refetch()}
      />
    );
  }

  const prefs = prefsQuery.data;
  const mandatorySet = new Set(prefs.mandatory_event_types);

  const handleSavePreferences = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await updatePrefs.mutateAsync({
        channels: (["EMAIL", "SMS", "WHATSAPP", "PUSH"] as ExternalChannelName[]).map((c) => ({
          channel: c,
          opted_in: channelMap[c],
        })),
        quiet_start: quietStart,
        quiet_end: quietEnd,
        timezone,
        muted_event_types: mutedEvents,
      });
      pushToast({
        variant: "success",
        title: t("common.saved"),
        message: t("notifications.prefs.savedMsg"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  const handleSendContactCode = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const res = await sendCode.mutateAsync({
        contact_type: verifyTargetType,
        contact_value: verifyValue.trim(),
      });
      setCodeSentMasked(res.masked_target);
      pushToast({
        variant: "success",
        title: t("notifications.prefs.codeSentTitle"),
        message: t("notifications.prefs.codeSentMsg", { target: res.masked_target }),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  const handleConfirmContactCode = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await confirmCode.mutateAsync({
        contact_type: verifyTargetType,
        code: verifyCode.trim(),
      });
      setCodeSentMasked(null);
      setVerifyCode("");
      pushToast({
        variant: "success",
        title: t("notifications.prefs.verifiedTitle"),
        message: t("notifications.prefs.verifiedMsg"),
      });
    } catch (err) {
      const mapped = mapApiError(err);
      pushToast({
        variant: "error",
        title: t("common.errorTitle"),
        message: mapped.backendMessage || mapped.message,
      });
    }
  };

  const handleToggleChannel = (ch: ChannelPreferenceItem) => {
    setChannelMap((prev) => ({ ...prev, [ch.channel]: !prev[ch.channel] }));
  };

  const handleToggleMute = (eventType: string) => {
    if (mandatorySet.has(eventType)) return;
    setMutedEvents((prev) =>
      prev.includes(eventType) ? prev.filter((x) => x !== eventType) : [...prev, eventType],
    );
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
              <Settings className="h-6 w-6 text-brand-600" aria-hidden="true" />
              <span>{t("notifications.prefs.title")}</span>
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t("notifications.prefs.subtitle")}</p>
          </div>
          <Button
            type="button"
            variant="secondary"
            disabled={sendTest.isPending}
            onClick={() =>
              void sendTest
                .mutateAsync()
                .then(() =>
                  pushToast({
                    variant: "success",
                    title: t("notifications.prefs.testSentTitle"),
                    message: t("notifications.prefs.testSentMsg"),
                  }),
                )
                .catch((err) => {
                  const mapped = mapApiError(err);
                  pushToast({
                    variant: "error",
                    title: t("common.errorTitle"),
                    message: mapped.backendMessage || mapped.message,
                  });
                })
            }
          >
            <Send className="h-4 w-4" aria-hidden="true" />
            <span>{t("notifications.prefs.sendTestBtn")}</span>
          </Button>
        </div>
      </section>

      {/* Contact verification card (Override 1) */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="flex items-center gap-2 text-lg font-bold text-slate-900">
          <MailCheck className="h-5 w-5 text-brand-600" aria-hidden="true" />
          <span>{t("notifications.prefs.verifyContactHeading")}</span>
        </h2>
        <p className="mt-1 text-xs text-slate-600">
          {t("notifications.prefs.verifyContactHelp")}
        </p>

        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-slate-800">
                {t("notifications.prefs.emailLabel")}
              </span>
              <StatusChip
                label={
                  prefs.email_verified_at
                    ? t("notifications.prefs.verifiedBadge")
                    : t("notifications.prefs.unverifiedBadge")
                }
                tone={prefs.email_verified_at ? "success" : "warning"}
              />
            </div>
            <p className="mt-1 font-mono text-xs text-slate-700">
              {prefs.email_masked ?? t("notifications.prefs.notProvided")}
            </p>
          </div>

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-slate-800">
                {t("notifications.prefs.mobileLabel")}
              </span>
              <StatusChip
                label={
                  prefs.mobile_verified_at
                    ? t("notifications.prefs.verifiedBadge")
                    : t("notifications.prefs.unverifiedBadge")
                }
                tone={prefs.mobile_verified_at ? "success" : "warning"}
              />
            </div>
            <p className="mt-1 font-mono text-xs text-slate-700">
              {prefs.mobile_masked ?? t("notifications.prefs.notProvided")}
            </p>
          </div>
        </div>

        <form onSubmit={(e) => void handleSendContactCode(e)} className="mt-4 grid gap-3 sm:grid-cols-3">
          <div>
            <label
              htmlFor="contact-verify-type"
              className="mb-1 block text-xs font-semibold text-slate-700"
            >
              {t("notifications.prefs.contactTypeLabel")}
            </label>
            <select
              id="contact-verify-type"
              value={verifyTargetType}
              onChange={(e) => {
                setVerifyTargetType(e.target.value as ContactType);
                setCodeSentMasked(null);
              }}
              className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm"
            >
              <option value="EMAIL">{t("notifications.prefs.emailLabel")}</option>
              <option value="MOBILE">{t("notifications.prefs.mobileLabel")}</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="contact-verify-value"
              className="mb-1 block text-xs font-semibold text-slate-700"
            >
              {verifyTargetType === "EMAIL"
                ? t("notifications.prefs.enterEmail")
                : t("notifications.prefs.enterMobile")}
            </label>
            <input
              id="contact-verify-value"
              type={verifyTargetType === "EMAIL" ? "email" : "tel"}
              required
              value={verifyValue}
              onChange={(e) => setVerifyValue(e.target.value)}
              placeholder={verifyTargetType === "EMAIL" ? "name@example.com" : "9876543210"}
              className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>

          <div className="flex items-end">
            <Button type="submit" variant="secondary" disabled={sendCode.isPending}>
              {t("notifications.prefs.sendVerifyCodeBtn")}
            </Button>
          </div>
        </form>

        {codeSentMasked && (
          <form
            onSubmit={(e) => void handleConfirmContactCode(e)}
            className="mt-4 flex flex-wrap items-end gap-3 rounded-xl border border-brand-200 bg-brand-50/50 p-4"
          >
            <div className="min-w-[200px] flex-1">
              <label
                htmlFor="contact-verify-otp"
                className="mb-1 block text-xs font-semibold text-slate-800"
              >
                {t("notifications.prefs.enterCodeLabel", { target: codeSentMasked })}
              </label>
              <input
                id="contact-verify-otp"
                type="text"
                required
                minLength={4}
                maxLength={12}
                value={verifyCode}
                onChange={(e) => setVerifyCode(e.target.value)}
                placeholder="123456"
                className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white px-3 text-sm"
              />
            </div>
            <Button type="submit" variant="primary" disabled={confirmCode.isPending}>
              {t("notifications.prefs.confirmCodeBtn")}
            </Button>
          </form>
        )}
      </section>

      {/* Channel opt-in, quiet hours & event mutes */}
      <form
        onSubmit={(e) => void handleSavePreferences(e)}
        className="space-y-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div>
          <h2 className="text-lg font-bold text-slate-900">
            {t("notifications.prefs.channelsHeading")}
          </h2>
          <p className="mt-1 text-xs text-slate-600">
            {t("notifications.prefs.channelsHelp")}
          </p>

          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            {prefs.channels.map((ch) => (
              <label
                key={ch.channel}
                className="flex min-h-[56px] cursor-pointer items-start justify-between gap-3 rounded-xl border border-slate-200 p-4 hover:bg-slate-50"
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-bold text-slate-900">{ch.channel}</span>
                    {!ch.contact_verified && (
                      <StatusChip label={t("notifications.prefs.needsVerify")} tone="warning" />
                    )}
                    {ch.last_failed_code && (
                      <StatusChip label={ch.last_failed_code} tone="danger" />
                    )}
                  </div>
                  <p className="text-xs text-slate-600">
                    {t(`notifications.prefs.channelDesc.${ch.channel}`)}
                  </p>
                  {ch.last_failed_code && (
                    <p className="inline-flex items-center gap-1 text-xs font-medium text-rose-700">
                      <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>
                        {t("notifications.prefs.deliveryFailedNotice", {
                          code: ch.last_failed_code,
                        })}
                      </span>
                    </p>
                  )}
                </div>

                <input
                  type="checkbox"
                  checked={channelMap[ch.channel] ?? false}
                  disabled={!ch.contact_verified && ch.channel !== "PUSH"}
                  onChange={() => handleToggleChannel(ch)}
                  className="mt-1 h-5 w-5 rounded border-slate-300 text-brand-600"
                />
              </label>
            ))}
          </div>
        </div>

        {/* Quiet hours & IANA timezone */}
        <div className="border-t border-slate-200 pt-5">
          <h2 className="text-lg font-bold text-slate-900">
            {t("notifications.prefs.quietHoursHeading")}
          </h2>
          <p className="mt-1 text-xs text-slate-600">
            {t("notifications.prefs.quietHoursHelp")}
          </p>

          <div className="mt-3 grid gap-4 sm:grid-cols-3">
            <div>
              <label htmlFor="quiet-start" className="mb-1 block text-xs font-semibold text-slate-700">
                {t("notifications.prefs.quietStart")}
              </label>
              <input
                id="quiet-start"
                type="time"
                value={quietStart}
                onChange={(e) => setQuietStart(e.target.value)}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 text-sm"
              />
            </div>

            <div>
              <label htmlFor="quiet-end" className="mb-1 block text-xs font-semibold text-slate-700">
                {t("notifications.prefs.quietEnd")}
              </label>
              <input
                id="quiet-end"
                type="time"
                value={quietEnd}
                onChange={(e) => setQuietEnd(e.target.value)}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 text-sm"
              />
            </div>

            <div>
              <label htmlFor="quiet-tz" className="mb-1 block text-xs font-semibold text-slate-700">
                {t("notifications.prefs.timezoneLabel")}
              </label>
              <input
                id="quiet-tz"
                list="iana-tz-options"
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                className="min-h-[44px] w-full rounded-xl border border-slate-300 px-3 text-sm"
              />
              <datalist id="iana-tz-options">
                {COMMON_TIMEZONES.map((tz) => (
                  <option key={tz} value={tz} />
                ))}
              </datalist>
            </div>
          </div>
        </div>

        {/* Event muting with mandatory locked */}
        <div className="border-t border-slate-200 pt-5">
          <h2 className="text-lg font-bold text-slate-900">
            {t("notifications.prefs.eventsHeading")}
          </h2>
          <p className="mt-1 text-xs text-slate-600">{t("notifications.prefs.eventsHelp")}</p>

          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {prefs.available_event_types.map((ev) => {
              const isMandatory = mandatorySet.has(ev);
              const isMuted = mutedEvents.includes(ev);
              return (
                <label
                  key={ev}
                  className={`flex min-h-[44px] items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs ${
                    isMandatory
                      ? "border-amber-200 bg-amber-50/70 text-amber-950"
                      : "border-slate-200 bg-slate-50 text-slate-800"
                  }`}
                >
                  <div className="flex items-center gap-2 font-mono font-semibold">
                    {isMandatory && <Lock className="h-3.5 w-3.5 text-amber-700" aria-hidden="true" />}
                    <span>{ev}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    {isMandatory ? (
                      <StatusChip label={t("notifications.mandatoryLocked")} tone="warning" />
                    ) : (
                      <input
                        type="checkbox"
                        aria-label={t("notifications.prefs.muteToggleAria", { event: ev })}
                        checked={!isMuted}
                        onChange={() => handleToggleMute(ev)}
                        className="h-4 w-4 rounded border-slate-300 text-brand-600"
                      />
                    )}
                  </div>
                </label>
              );
            })}
          </div>
        </div>

        <div className="flex justify-end border-t border-slate-100 pt-4">
          <Button type="submit" variant="primary" disabled={updatePrefs.isPending}>
            <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
            <span>{t("notifications.prefs.saveBtn")}</span>
          </Button>
        </div>
      </form>
    </div>
  );
}
