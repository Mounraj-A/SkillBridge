import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { AppProviders } from "../app/providers";
import { AppRoutes } from "../app/routes";
import { ToastContainer } from "../components/ToastContainer";
import { useAuthStore } from "../features/auth/store";
import { AdminQualificationImportPage } from "../features/admin/qualifications/AdminQualificationImportPage";
import { AdminQualificationsPage } from "../features/admin/qualifications/AdminQualificationsPage";
import { apiClient } from "../services/apiClient";

function renderImportPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/admin/qualifications/import"]}>
        <AdminQualificationImportPage />
        <ToastContainer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("AdminQualificationImportPage and Admin RoleGuard", () => {
  it("runs dry-run first, shows row-level validation errors, then imports once valid", async () => {
    const postSpy = vi
      .spyOn(apiClient, "post")
      .mockResolvedValueOnce({
        data: {
          success: true,
          data: {
            dry_run: true,
            valid: false,
            format: "csv",
            qualification_code: "QP-ILLUSTRATIVE-001",
            version: "1.0",
            version_id: null,
            version_status: null,
            embedding_status: null,
            summary: {},
            errors: [
              { row: 2, field: "max_score", message: "NUMERIC criteria require max_score > 0." },
              {
                row: 3,
                field: "allowed_outcomes",
                message: "CATEGORICAL criteria require at least 2 allowed_outcomes.",
              },
            ],
          },
          error: null,
          traceId: "tr-dry-fail",
        },
      })
      .mockResolvedValueOnce({
        data: {
          success: true,
          data: {
            dry_run: true,
            valid: true,
            format: "csv",
            qualification_code: "QP-ILLUSTRATIVE-001",
            version: "1.0",
            version_id: null,
            version_status: null,
            embedding_status: null,
            summary: { packs: 1, nos: 5, criteria: 6, rubrics: 6 },
            errors: [],
          },
          error: null,
          traceId: "tr-dry-ok",
        },
      })
      .mockResolvedValueOnce({
        data: {
          success: true,
          data: {
            dry_run: false,
            valid: true,
            format: "csv",
            qualification_code: "QP-ILLUSTRATIVE-001",
            version: "1.0",
            version_id: 1,
            version_status: "DRAFT",
            embedding_status: "PENDING",
            summary: { packs: 1, nos: 5, criteria: 6, rubrics: 6 },
            errors: [],
          },
          error: null,
          traceId: "tr-commit",
        },
      });

    const user = userEvent.setup();
    renderImportPage();

    const fileInput = screen.getByLabelText(/choose .json or .csv/i);
    const badFile = new File(["bad,csv"], "bad.csv", { type: "text/csv" });
    await user.upload(fileInput, badFile);

    const commitBtn = screen.getByRole("button", { name: /confirm & import/i });
    expect(commitBtn).toBeDisabled();

    await user.click(screen.getByRole("button", { name: /run dry run validation/i }));

    expect(
      await screen.findByText(/NUMERIC criteria require max_score > 0\./i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/CATEGORICAL criteria require at least 2 allowed_outcomes\./i),
    ).toBeInTheDocument();
    expect(commitBtn).toBeDisabled();

    // Upload clean file -> dry run passes -> commit enabled
    const goodFile = new File(["good,csv"], "good.csv", { type: "text/csv" });
    await user.upload(fileInput, goodFile);
    await user.click(screen.getByRole("button", { name: /run dry run validation/i }));

    expect(await screen.findByText(/dry run passed with zero errors/i)).toBeInTheDocument();
    expect(commitBtn).toBeEnabled();

    await user.click(commitBtn);
    expect(postSpy).toHaveBeenNthCalledWith(
      3,
      "/qualifications/import?dry_run=false",
      expect.any(FormData),
      { headers: { "Content-Type": "multipart/form-data" } },
    );

    vi.restoreAllMocks();
  });

  it("blocks non-admin users from /admin/qualifications and renders ILLUSTRATIVE badge for ADMIN", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/qualifications") {
        return {
          data: {
            success: true,
            data: [
              {
                id: 1,
                code: "QP-ILLUSTRATIVE-001",
                title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
                nsqf_level: null,
                sector: "Apparel & Tailoring (ILLUSTRATIVE)",
                status: "ACTIVE",
                is_illustrative: true,
                created_at: "2026-12-04T00:00:00Z",
                updated_at: "2026-12-04T00:00:00Z",
                versions: [
                  {
                    id: 10,
                    qualification_id: 1,
                    version: "1.0",
                    status: "DRAFT",
                    is_active: false,
                    effective_from: null,
                    effective_to: null,
                    retired_at: null,
                    embedding_status: "DONE",
                    embedding_model: "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
                    embedding_error: null,
                    created_at: "2026-12-04T00:00:00Z",
                    updated_at: "2026-12-04T00:00:00Z",
                  },
                ],
              },
            ],
            error: null,
            traceId: "t-qual-list",
          },
        };
      }
      if (url === "/workers/me") {
        return {
          data: {
            success: true,
            data: { id: 1, user_id: 3, completion_percentage: 20, missing_items: [] },
            error: null,
            traceId: "t-prof",
          },
        };
      }
      return { data: { success: true, data: [], error: null, traceId: "t-other" } };
    });

    // 1. WORKER attempting to open /admin/qualifications is redirected to /worker
    useAuthStore.getState().setSession({
      accessToken: "worker-tok",
      refreshToken: "worker-ref",
      user: {
        id: 3,
        name: "Lakshmi",
        mobile: "9000000003",
        email: null,
        role: "WORKER",
        status: "ACTIVE",
        language: "en",
      },
    });
    const workerRender = render(
      <AppProviders>
        <MemoryRouter initialEntries={["/admin/qualifications"]}>
          <AppRoutes />
        </MemoryRouter>
      </AppProviders>,
    );
    expect(
      await screen.findByRole("heading", { name: /welcome, lakshmi/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/qualification management/i)).not.toBeInTheDocument();
    workerRender.unmount();

    // 2. ADMIN sees Qualification Management and ILLUSTRATIVE badge
    useAuthStore.getState().setSession({
      accessToken: "admin-tok",
      refreshToken: "admin-ref",
      user: {
        id: 1,
        name: "Admin",
        mobile: "9000000001",
        email: "admin@skillbridge.local",
        role: "ADMIN",
        status: "ACTIVE",
        language: "en",
      },
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <AdminQualificationsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText(/QP-ILLUSTRATIVE-001/i)).toBeInTheDocument();
    expect(screen.getByText(/^ILLUSTRATIVE$/)).toBeInTheDocument();
    expect(screen.getByText(/Embeddings: DONE/i)).toBeInTheDocument();

    vi.restoreAllMocks();
  });
});
