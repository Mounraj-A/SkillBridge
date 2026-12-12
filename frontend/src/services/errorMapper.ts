import axios from "axios";

import i18n from "../i18n";

export interface ApiEnvelope<T> {
  success: boolean;
  data: T | null;
  error: {
    code: string;
    message: string;
    details?: unknown;
  } | null;
  traceId: string;
}

export function unwrapEnvelope<T>(envelope: ApiEnvelope<T>): T {
  if (envelope.data === null || envelope.data === undefined) {
    throw new Error(envelope.error?.message || "Unexpected empty API response.");
  }
  return envelope.data;
}

export interface MappedApiError {
  status?: number;
  code: string;
  message: string;
  backendMessage?: string;
  traceId?: string;
}

const MAPPED_STATUS_CODES = new Set([401, 403, 409, 422, 429]);

export function mapApiError(err: unknown): MappedApiError {
  if (axios.isAxiosError(err)) {
    const status = err.response?.status;
    const envelope = err.response?.data as Partial<ApiEnvelope<unknown>> | undefined;
    const headerTrace = err.response?.headers?.["x-trace-id"] as string | undefined;
    const traceId = envelope?.traceId || headerTrace;
    const code = envelope?.error?.code || (status ? `HTTP_${status}` : "NETWORK_ERROR");
    const backendMessage = envelope?.error?.message;
    const details = envelope?.error?.details as { missing_consents?: unknown } | undefined;

    if (!err.response) {
      return {
        code: "NETWORK_ERROR",
        message: i18n.t("errors.network"),
      };
    }

    if (code === "CONSENT_REQUIRED") {
      const missingConsents = Array.isArray(details?.missing_consents)
        ? details.missing_consents.filter((c): c is string => typeof c === "string")
        : [];
      let message = i18n.t("errors.CONSENT_REQUIRED");
      if (missingConsents.includes("MEDIA")) {
        message = i18n.t("worker.voice.consentRequired");
      } else if (missingConsents.includes("AI")) {
        message = i18n.t("worker.skills.aiConsentRequired");
      }
      return {
        status,
        code,
        message,
        backendMessage,
        traceId,
      };
    }

    if (status && MAPPED_STATUS_CODES.has(status)) {
      return {
        status,
        code,
        message: i18n.t(`errors.${status}`),
        backendMessage,
        traceId,
      };
    }

    return {
      status,
      code,
      message: backendMessage || i18n.t("errors.generic"),
      backendMessage,
      traceId,
    };
  }

  return {
    code: "UNKNOWN_ERROR",
    message: err instanceof Error ? err.message : i18n.t("errors.generic"),
  };
}
