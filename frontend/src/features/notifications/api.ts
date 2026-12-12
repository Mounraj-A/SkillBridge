import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../services/apiClient";
import { ApiEnvelope, unwrapEnvelope } from "../../services/errorMapper";

export type ChannelName = "IN_APP" | "EMAIL" | "SMS" | "WHATSAPP" | "PUSH";
export type ExternalChannelName = "EMAIL" | "SMS" | "WHATSAPP" | "PUSH";
export type ContactType = "EMAIL" | "MOBILE";

export interface NotificationItem {
  id: number;
  notification_type: string;
  title: string;
  body: string;
  entity_type: string;
  entity_id: string;
  deep_link: string | null;
  mandatory: boolean;
  read_at: string | null;
  created_at: string;
}

export interface NotificationListResponse {
  items: NotificationItem[];
  total: number;
  unread_count: number;
  page: number;
  page_size: number;
}

export interface ChannelPreferenceItem {
  channel: ExternalChannelName;
  opted_in: boolean;
  opted_in_at: string | null;
  version: number;
  contact_verified: boolean;
  masked_contact: string | null;
  last_failed_code: string | null;
  last_failed_at: string | null;
}

export interface NotificationPreferences {
  email_masked: string | null;
  mobile_masked: string | null;
  email_verified_at: string | null;
  mobile_verified_at: string | null;
  channels: ChannelPreferenceItem[];
  quiet_start: string;
  quiet_end: string;
  timezone: string;
  muted_event_types: string[];
  mandatory_event_types: string[];
  urgent_event_types: string[];
  available_event_types: string[];
}

export interface UpdatePreferencesPayload {
  channels?: Array<{ channel: ExternalChannelName; opted_in: boolean }>;
  quiet_start?: string;
  quiet_end?: string;
  timezone?: string;
  muted_event_types?: string[];
}

export interface ContactVerificationStatus {
  contact_type: ContactType;
  masked_target: string;
  expires_in_minutes: number;
  verified_at: string | null;
}

export interface NotificationTemplate {
  id: number;
  event_type: string;
  channel: ChannelName;
  language: "en" | "ta";
  subject: string | null;
  body: string;
  active: boolean;
  needs_native_review: boolean;
  version: number;
  updated_by: number | null;
  updated_at: string;
  warnings: string[];
}

export interface TemplatePreviewResponse {
  subject: string | null;
  body: string;
  warnings: string[];
}

export interface AdminDeliveryRow {
  id: number;
  notification_id: number;
  channel: ChannelName;
  status: string;
  attempts: number;
  last_error_code: string | null;
  suppressed_reason: string | null;
  requested_language: string | null;
  rendered_language: string | null;
  fallback_used: boolean;
  masked_target: string | null;
  queued_at: string;
  sent_at: string | null;
  next_attempt_at: string | null;
}

export interface AdminDeliveriesListResponse {
  items: AdminDeliveryRow[];
  total: number;
  counts_by_status: Record<string, number>;
  counts_by_channel: Record<string, number>;
}

export function useMyNotificationsQuery(
  unreadOnly = false,
  page = 1,
  pageSize = 20,
  enabled = true,
) {
  return useQuery<NotificationListResponse>({
    queryKey: ["notifications", { unreadOnly, page, pageSize }],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<NotificationListResponse>>("/notifications", {
        params: { unread_only: unreadOnly, page, page_size: pageSize },
      });
      return unwrapEnvelope(res.data);
    },
    enabled,
  });
}

export function useMarkNotificationReadMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (notificationId: number) => {
      const res = await apiClient.post<ApiEnvelope<NotificationItem>>(
        `/notifications/${notificationId}/read`,
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["notifications"] });
      void qc.invalidateQueries({ queryKey: ["worker", "notifications"] });
    },
  });
}

export function useMarkAllNotificationsReadMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const res = await apiClient.post<ApiEnvelope<{ marked_count: number }>>(
        "/notifications/read-all",
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["notifications"] });
      void qc.invalidateQueries({ queryKey: ["worker", "notifications"] });
    },
  });
}

export function useNotificationPreferencesQuery() {
  return useQuery<NotificationPreferences>({
    queryKey: ["notifications", "preferences"],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<NotificationPreferences>>(
        "/notifications/preferences",
      );
      return unwrapEnvelope(res.data);
    },
  });
}

export function useUpdateNotificationPreferencesMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: UpdatePreferencesPayload) => {
      const res = await apiClient.put<ApiEnvelope<NotificationPreferences>>(
        "/notifications/preferences",
        payload,
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: (data) => {
      qc.setQueryData(["notifications", "preferences"], data);
    },
  });
}

export function useSendContactCodeMutation() {
  return useMutation({
    mutationFn: async (payload: { contact_type: ContactType; contact_value: string }) => {
      const res = await apiClient.post<ApiEnvelope<ContactVerificationStatus>>(
        "/notifications/contacts/send-code",
        payload,
      );
      return unwrapEnvelope(res.data);
    },
  });
}

export function useConfirmContactCodeMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (payload: { contact_type: ContactType; code: string }) => {
      const res = await apiClient.post<ApiEnvelope<ContactVerificationStatus>>(
        "/notifications/contacts/confirm",
        payload,
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["notifications", "preferences"] });
    },
  });
}

export function useSendTestNotificationMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const res = await apiClient.post<ApiEnvelope<NotificationItem>>("/notifications/test");
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["notifications"] });
    },
  });
}

export function useAdminTemplatesQuery(eventType?: string) {
  return useQuery<NotificationTemplate[]>({
    queryKey: ["admin", "notifications", "templates", { eventType }],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<NotificationTemplate[]>>(
        "/admin/notifications/templates",
        { params: eventType ? { event_type: eventType } : undefined },
      );
      return unwrapEnvelope(res.data);
    },
  });
}

export function useAdminUpsertTemplateMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      event_type: string;
      channel: ChannelName;
      language: "en" | "ta";
      subject: string | null;
      body: string;
      needs_native_review?: boolean;
    }) => {
      const { event_type, channel, language, ...payload } = args;
      const res = await apiClient.put<ApiEnvelope<NotificationTemplate>>(
        `/admin/notifications/templates/${event_type}/${channel}/${language}`,
        payload,
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "notifications", "templates"] });
    },
  });
}

export function useAdminPreviewTemplateMutation() {
  return useMutation({
    mutationFn: async (payload: {
      channel: ChannelName;
      language: "en" | "ta";
      subject: string | null;
      body: string;
    }) => {
      const res = await apiClient.post<ApiEnvelope<TemplatePreviewResponse>>(
        "/admin/notifications/templates/preview",
        payload,
      );
      return unwrapEnvelope(res.data);
    },
  });
}

export function useAdminDeliveriesQuery(
  statusFilter?: string,
  channelFilter?: string,
  page = 1,
  pageSize = 30,
) {
  return useQuery<AdminDeliveriesListResponse>({
    queryKey: ["admin", "notifications", "deliveries", { statusFilter, channelFilter, page, pageSize }],
    queryFn: async () => {
      const res = await apiClient.get<ApiEnvelope<AdminDeliveriesListResponse>>(
        "/admin/notifications/deliveries",
        {
          params: {
            status_filter: statusFilter || undefined,
            channel_filter: channelFilter || undefined,
            page,
            page_size: pageSize,
          },
        },
      );
      return unwrapEnvelope(res.data);
    },
  });
}

export function useAdminRetryDeliveryMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (deliveryId: number) => {
      const res = await apiClient.post<ApiEnvelope<AdminDeliveryRow>>(
        `/admin/notifications/deliveries/${deliveryId}/retry`,
      );
      return unwrapEnvelope(res.data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "notifications", "deliveries"] });
    },
  });
}
