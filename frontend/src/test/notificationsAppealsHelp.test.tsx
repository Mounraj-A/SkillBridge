import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AppealsQueuePage } from "../features/appeals/AppealsQueuePage";
import { WorkerAppealsPage } from "../features/appeals/WorkerAppealsPage";
import * as appealsApi from "../features/appeals/api";
import { useAuthStore } from "../features/auth/store";
import { HelpCentrePage } from "../features/help/HelpCentrePage";
import { NextStepsCard } from "../features/help/NextStepsCard";
import * as helpApi from "../features/help/api";
import { NotificationBell } from "../features/notifications/NotificationBell";
import { NotificationSettingsPage } from "../features/notifications/NotificationSettingsPage";
import { NotificationsPage } from "../features/notifications/NotificationsPage";
import * as notificationsApi from "../features/notifications/api";
import * as workerApi from "../features/worker/api";
import "../i18n";

function renderPage(ui: React.ReactElement, path = "/", routePath = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <ToastContainer />
        <Routes>
          <Route path={routePath} element={ui} />
          <Route path="/notifications" element={<div>Notifications Route</div>} />
          <Route path="/notifications/preferences" element={<div>Prefs Route</div>} />
          <Route path="/help" element={<div>Help Route</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("P24 Notifications, Appeals, and Help UI", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    useAuthStore.getState().clearSession();
  });

  it("renders notification bell and notifications centre with unread filter and mark-read actions", async () => {
    useAuthStore.getState().setSession({
      accessToken: "mem-tok",
      refreshToken: "mem-ref",
      user: {
        id: 5,
        name: "Selvi Worker",
        mobile: "9876543210",
        email: "selvi@example.com",
        role: "WORKER",
        status: "ACTIVE",
        language: "en",
      },
    });

    const markAllSpy = vi.fn().mockResolvedValue({ marked_count: 1 });
    vi.spyOn(notificationsApi, "useMyNotificationsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        items: [
          {
            id: 11,
            notification_type: "REPORT_DECISION_RECORDED",
            title: "Decision recorded",
            body: "A decision on your assessment has been recorded. View details at /worker/reports",
            entity_type: "assessment_report",
            entity_id: "7",
            deep_link: "/worker/reports",
            mandatory: true,
            read_at: null,
            created_at: "2026-12-09T10:00:00Z",
          },
        ],
        total: 1,
        unread_count: 1,
        page: 1,
        page_size: 20,
      },
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof notificationsApi.useMyNotificationsQuery>);
    vi.spyOn(notificationsApi, "useMarkNotificationReadMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof notificationsApi.useMarkNotificationReadMutation>);
    vi.spyOn(notificationsApi, "useMarkAllNotificationsReadMutation").mockReturnValue({
      mutateAsync: markAllSpy,
      isPending: false,
    } as unknown as ReturnType<typeof notificationsApi.useMarkAllNotificationsReadMutation>);

    renderPage(
      <div>
        <NotificationBell />
        <NotificationsPage />
      </div>,
    );

    expect(screen.getByTestId("notification-unread-badge")).toHaveTextContent("1");
    expect(screen.getByText(/never include scores, approval outcomes/i)).toBeInTheDocument();
    expect(screen.getByText("Mandatory In-App")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Mark all read/i }));
    await waitFor(() => expect(markAllSpy).toHaveBeenCalledTimes(1));
  });

  it("renders NotificationSettingsPage with mandatory events locked, quiet hours, and permanent failure code", async () => {
    const updateMut = vi.fn().mockResolvedValue({});
    vi.spyOn(notificationsApi, "useNotificationPreferencesQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        email_masked: "s***@example.com",
        mobile_masked: "******3210",
        email_verified_at: "2026-12-09T09:00:00Z",
        mobile_verified_at: null,
        channels: [
          {
            channel: "EMAIL",
            opted_in: true,
            opted_in_at: "2026-12-09T09:05:00Z",
            version: 1,
            contact_verified: true,
            masked_contact: "s***@example.com",
            last_failed_code: "INVALID_ADDRESS",
            last_failed_at: "2026-12-09T10:00:00Z",
          },
          {
            channel: "SMS",
            opted_in: false,
            opted_in_at: null,
            version: 1,
            contact_verified: false,
            masked_contact: "******3210",
            last_failed_code: null,
            last_failed_at: null,
          },
        ],
        quiet_start: "21:00",
        quiet_end: "07:00",
        timezone: "Asia/Kolkata",
        muted_event_types: ["TRAINING_PLAN_READY"],
        mandatory_event_types: ["REPORT_DECISION_RECORDED", "SECURITY_ALERT"],
        urgent_event_types: ["SECURITY_ALERT", "TEST_NOTIFICATION"],
        available_event_types: [
          "REPORT_DECISION_RECORDED",
          "SECURITY_ALERT",
          "TRAINING_PLAN_READY",
        ],
      },
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof notificationsApi.useNotificationPreferencesQuery>);
    vi.spyOn(notificationsApi, "useUpdateNotificationPreferencesMutation").mockReturnValue({
      mutateAsync: updateMut,
      isPending: false,
    } as unknown as ReturnType<typeof notificationsApi.useUpdateNotificationPreferencesMutation>);
    vi.spyOn(notificationsApi, "useSendContactCodeMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof notificationsApi.useSendContactCodeMutation>);
    vi.spyOn(notificationsApi, "useConfirmContactCodeMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof notificationsApi.useConfirmContactCodeMutation>);
    vi.spyOn(notificationsApi, "useSendTestNotificationMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof notificationsApi.useSendTestNotificationMutation>);

    renderPage(<NotificationSettingsPage />, "/notifications/preferences", "/notifications/preferences");

    expect(screen.getAllByText("Required In-App").length).toBe(2);
    expect(screen.queryByLabelText(/Toggle REPORT_DECISION_RECORDED/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/Toggle TRAINING_PLAN_READY/i)).toBeInTheDocument();
    expect(screen.getAllByText(/INVALID_ADDRESS/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Opt-in remains unchanged until updated/i)).toBeInTheDocument();
    expect(screen.getByDisplayValue("21:00")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Asia/Kolkata")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Save preferences/i }));
    await waitFor(() =>
      expect(updateMut).toHaveBeenCalledWith(
        expect.objectContaining({
          quiet_start: "21:00",
          quiet_end: "07:00",
          timezone: "Asia/Kolkata",
        }),
      ),
    );
  });

  it("enforces plain-text validation and OTHER category on WorkerAppealsPage and restricts ASSESSOR on AppealsQueuePage", async () => {
    const createAppealSpy = vi.fn().mockResolvedValue({});
    vi.spyOn(workerApi, "useWorkerAssessmentsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: [{ id: 22, qualification_title: "Tailoring Level 3", status: "APPROVED" }],
    } as unknown as ReturnType<typeof workerApi.useWorkerAssessmentsQuery>);
    vi.spyOn(appealsApi, "useWorkerAppealsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: [],
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof appealsApi.useWorkerAppealsQuery>);
    vi.spyOn(appealsApi, "useCreateWorkerAppealMutation").mockReturnValue({
      mutateAsync: createAppealSpy,
      isPending: false,
    } as unknown as ReturnType<typeof appealsApi.useCreateWorkerAppealMutation>);
    vi.spyOn(appealsApi, "useWithdrawWorkerAppealMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof appealsApi.useWithdrawWorkerAppealMutation>);

    renderPage(<WorkerAppealsPage />, "/worker/appeals", "/worker/appeals");

    await userEvent.selectOptions(screen.getByLabelText(/Appeal subject/i), "OTHER");
    expect(screen.getByLabelText(/Category/i)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText(/Category/i), "scheduling");

    // HTML markup blocked client-side
    await userEvent.type(screen.getByLabelText(/Concern details/i), "<script>bad</script>");
    await userEvent.click(screen.getByRole("button", { name: /Submit Appeal/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/plain text only/i);
    expect(createAppealSpy).not.toHaveBeenCalled();

    // Plain text submits cleanly
    await userEvent.clear(screen.getByLabelText(/Concern details/i));
    await userEvent.type(
      screen.getByLabelText(/Concern details/i),
      "Requesting human clarification of scheduled session timing.",
    );
    await userEvent.click(screen.getByRole("button", { name: /Submit Appeal/i }));
    await waitFor(() =>
      expect(createAppealSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          assignment_id: 22,
          subject_type: "OTHER",
          category: "scheduling",
        }),
      ),
    );
  });

  it("restricts ASSESSOR to internal notes without official response action on AppealsQueuePage", async () => {
    // Assessor handler view exposes internal triage notes only, NEVER Send Official Response
    useAuthStore.getState().setSession({
      accessToken: "tok-a",
      refreshToken: "ref-a",
      user: {
        id: 2,
        name: "Assessor R",
        mobile: null,
        email: "assessor@example.com",
        role: "ASSESSOR",
        status: "ACTIVE",
        language: "en",
      },
    });
    vi.spyOn(appealsApi, "useHandlerAppealsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: [
        {
          id: 91,
          assignment_id: 22,
          qualification_code: "QP-01",
          qualification_title: "Tailoring Level 3",
          subject_type: "OTHER",
          category: "scheduling",
          subject_ref: null,
          reason: "Time mismatch in log",
          status: "OPEN",
          response_text: null,
          responded_at: null,
          closed_at: null,
          version: 1,
          created_at: "2026-12-09T10:00:00Z",
          updated_at: "2026-12-09T10:00:00Z",
          disclaimer: "Official changes happen only through formal reassessment.",
          worker_id: 5,
          worker_display_name: "Selvi Worker",
          assigned_to: null,
          internal_note: null,
          responded_by: null,
          events: [],
        },
      ],
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof appealsApi.useHandlerAppealsQuery>);
    vi.spyOn(appealsApi, "useStartAppealReviewMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof appealsApi.useStartAppealReviewMutation>);
    vi.spyOn(appealsApi, "useAddAppealInternalNoteMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof appealsApi.useAddAppealInternalNoteMutation>);
    vi.spyOn(appealsApi, "useRespondAppealMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof appealsApi.useRespondAppealMutation>);
    vi.spyOn(appealsApi, "useCloseAppealMutation").mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    } as unknown as ReturnType<typeof appealsApi.useCloseAppealMutation>);

    renderPage(<AppealsQueuePage />, "/appeals", "/appeals");
    await userEvent.click(screen.getByRole("button", { name: /Manage/i }));
    expect(
      screen.getByText(/Formal worker responses come from Admin or an independent Awarding Reviewer/i),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Send Official Response/i })).not.toBeInTheDocument();
  });

  it("renders NextStepsCard without outcome words and searches static FAQ entries on HelpCentrePage", async () => {
    vi.spyOn(helpApi, "useNextStepsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: [
        {
          step_key: "VIEW_RELEASED_REPORT",
          priority: 7,
          title_key: "help.next.worker.viewReportTitle",
          description_key: "help.next.worker.viewReportDesc",
          action_label_key: "help.next.worker.viewReportBtn",
          link: "/worker/reports",
          count: null,
        },
      ],
    } as unknown as ReturnType<typeof helpApi.useNextStepsQuery>);

    renderPage(
      <div>
        <NextStepsCard />
        <HelpCentrePage />
      </div>,
    );

    const card = screen.getAllByTestId("next-steps-card")[0];
    expect(card).toHaveTextContent(/View your finalised report summary/i);
    expect(card.textContent?.toLowerCase()).not.toContain("rejected");
    expect(card.textContent?.toLowerCase()).not.toContain("pass/fail");

    const searchInput = screen.getByLabelText(/Search help topics/i);
    await userEvent.type(searchInput, "quiet hours");
    expect(screen.getByText(/How do quiet hours affect notifications/i)).toBeInTheDocument();
    expect(
      screen.queryByText(/Is a SkillBridge report an official trade certificate/i),
    ).not.toBeInTheDocument();
  });
});
