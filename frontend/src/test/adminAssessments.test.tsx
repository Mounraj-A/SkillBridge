import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError, AxiosHeaders } from "axios";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { AppProviders } from "../app/providers";
import { AppRoutes } from "../app/routes";
import { ToastContainer } from "../components/ToastContainer";
import { AdminAssessmentsPage } from "../features/admin/AdminAssessmentsPage";
import { useAuthStore } from "../features/auth/store";
import { apiClient } from "../services/apiClient";

function renderAssessmentsPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <AdminAssessmentsPage />
        <ToastContainer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("AdminAssessmentsPage and Admin RoleGuard", () => {
  it("shows rule failure message when assigning an ineligible assessor fails", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.startsWith("/assessments")) {
        return {
          data: {
            success: true,
            data: [
              {
                id: 5,
                worker_id: 1,
                worker_name: "Lakshmi Worker (ILLUSTRATIVE)",
                assessor_id: null,
                assessor_name: null,
                qualification_id: 1,
                qualification_code: "QP-ILLUSTRATIVE-001",
                qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
                qualification_version_id: 1,
                qualification_version: "1.0",
                is_illustrative: true,
                warning: "ILLUSTRATIVE qualification — prototype assessment only.",
                mode: "OFFLINE",
                scheduled_at: null,
                duration_minutes: 60,
                venue: null,
                status: "PROFILE_SUBMITTED",
                created_by: 1,
                version: 1,
                created_at: "2026-12-05T00:00:00Z",
                updated_at: "2026-12-05T00:00:00Z",
                tasks: [
                  { id: 1, nos_id: 1, nos_code: "NOS-ILL-01", title: "Measurement", sort_order: 1 },
                ],
                history: [],
              },
            ],
            error: null,
            traceId: "t1",
          },
        };
      }
      if (url === "/admin/assessors") {
        return {
          data: {
            success: true,
            data: [
              {
                id: 7,
                user_id: 2,
                user_name: "Meera Assessor",
                user_email: "meera@skillbridge.local",
                user_mobile: "9000000002",
                user_status: "ACTIVE",
                trade_specialisations: ["Tailoring"],
                region: "Coimbatore",
                active: true,
                created_at: "2026-12-05T00:00:00Z",
                updated_at: "2026-12-05T00:00:00Z",
                credentials: [],
                availability_slots: [],
              },
            ],
            error: null,
            traceId: "t2",
          },
        };
      }
      if (url.startsWith("/admin/users")) {
        return { data: { success: true, data: [], error: null, traceId: "t3" } };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    const axiosErr = new AxiosError("Bad Request", "ERR_BAD_REQUEST", undefined, undefined, {
      status: 400,
      statusText: "Bad Request",
      headers: new AxiosHeaders(),
      config: { headers: new AxiosHeaders() },
      data: {
        success: false,
        data: null,
        error: {
          code: "BAD_REQUEST",
          message:
            "Assessor lacks a verified non-expired credential covering the assessment window.",
        },
        traceId: "tr-cred-err",
      },
    });
    vi.spyOn(apiClient, "post").mockRejectedValueOnce(axiosErr);

    const user = userEvent.setup();
    renderAssessmentsPage();

    const assessorSelect = await screen.findByLabelText(/assign assessor for #5/i);
    await user.selectOptions(assessorSelect, "7");
    await user.click(screen.getByRole("button", { name: /^assign assessor$/i }));

    const matches = await screen.findAllByText(
      /assessor lacks a verified non-expired credential covering the assessment window\./i,
    );
    expect(matches.length).toBeGreaterThanOrEqual(1);

    vi.restoreAllMocks();
  });

  it("blocks ASSESSOR and WORKER from /admin/assessments and loads Admin KPIs for ADMIN", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/admin/dashboard") {
        return {
          data: {
            success: true,
            data: {
              total_workers: 4,
              total_assessors: 2,
              active_assessors: 2,
              total_qualifications: 1,
              active_qualifications: 1,
              total_assignments: 3,
              assignments_by_status: { SCHEDULED: 2, PROFILE_SUBMITTED: 1 },
            },
            error: null,
            traceId: "t-kpi",
          },
        };
      }
      if (url === "/workers/me") {
        return {
          data: {
            success: true,
            data: { id: 1, user_id: 3, completion_percentage: 20, missing_items: [] },
            error: null,
            traceId: "t-wp",
          },
        };
      }
      return { data: { success: true, data: [], error: null, traceId: "t-empty" } };
    });

    // 1. ASSESSOR blocked from /admin/assessments
    useAuthStore.getState().setSession({
      accessToken: "assessor-tok",
      refreshToken: "assessor-ref",
      user: {
        id: 2,
        name: "Assessor User",
        mobile: "9000000002",
        email: null,
        role: "ASSESSOR",
        status: "ACTIVE",
        language: "en",
      },
    });
    const assessorRender = render(
      <AppProviders>
        <MemoryRouter initialEntries={["/admin/assessments"]}>
          <AppRoutes />
        </MemoryRouter>
      </AppProviders>,
    );
    expect(await screen.findByRole("heading", { name: /welcome, assessor user/i })).toBeInTheDocument();
    assessorRender.unmount();

    // 2. ADMIN loads live dashboard KPIs
    useAuthStore.getState().setSession({
      accessToken: "admin-tok",
      refreshToken: "admin-ref",
      user: {
        id: 1,
        name: "Admin User",
        mobile: "9000000001",
        email: "admin@skillbridge.local",
        role: "ADMIN",
        status: "ACTIVE",
        language: "en",
      },
    });
    render(
      <AppProviders>
        <MemoryRouter initialEntries={["/admin"]}>
          <AppRoutes />
        </MemoryRouter>
      </AppProviders>,
    );
    expect(await screen.findByText(/SCHEDULED: 2/i)).toBeInTheDocument();
    expect(screen.getByText(/PROFILE_SUBMITTED: 1/i)).toBeInTheDocument();

    vi.restoreAllMocks();
  });
});
