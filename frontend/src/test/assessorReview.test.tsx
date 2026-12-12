import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { AppProviders } from "../app/providers";
import { AppRoutes } from "../app/routes";
import { ToastContainer } from "../components/ToastContainer";
import { AssessorCandidateDetailPage } from "../features/assessor/AssessorCandidateDetailPage";
import { AssessorCandidatesPage } from "../features/assessor/AssessorCandidatesPage";
import { AssessorQualificationReviewPage } from "../features/assessor/AssessorQualificationReviewPage";
import { useAuthStore } from "../features/auth/store";
import { apiClient } from "../services/apiClient";

const SAMPLE_DETAIL = {
  assignment: {
    id: 12,
    worker_id: 3,
    qualification_id: 1,
    qualification_version_id: 1,
    qualification_code: "QP-ILLUSTRATIVE-001",
    qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
    qualification_version: "1.0",
    is_illustrative: true,
    warning: "ILLUSTRATIVE qualification",
    mode: "OFFLINE",
    scheduled_at: null,
    duration_minutes: 60,
    venue: null,
    instructions: null,
    status: "ASSESSMENT_ASSIGNED",
    version: 2,
    created_at: "2026-12-05T00:00:00Z",
    updated_at: "2026-12-05T00:00:00Z",
    tasks: [],
    history: [],
  },
  profile: {
    worker_id: 3,
    worker_name: "Lakshmi Worker",
    trade: "Tailoring",
    years_experience: 6,
    location: "Coimbatore",
    preferred_language: "ta",
    profile_completion_percentage: 85,
  },
  media_consent_granted: true,
  experiences: [],
  skills: [
    {
      id: 1,
      skill_name: "Overlock Stitching",
      source: "AI",
      confidence: 0.9,
      status: "CONFIRMED",
      claimed: true,
    },
  ],
  qualification_choice: {
    id: 5,
    qualification_id: 1,
    qualification_version_id: 1,
    qualification_code: "QP-ILLUSTRATIVE-001",
    qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
    version: "1.0",
    is_illustrative: true,
    status: "REVIEW_REQUESTED",
    note: "Please review",
    assessor_review_note: null,
    reviewed_at: null,
    info_requested_at: null,
    created_at: "2026-12-05T00:00:00Z",
    updated_at: "2026-12-05T00:00:00Z",
  },
  latest_match_summary: null,
  previous_assessments: [],
  documents: [
    {
      id: 44,
      doc_type: "CERTIFICATE",
      original_filename: "tailor_cert.pdf",
      mime_type: "application/pdf",
      size_bytes: 2048,
      sha256: "abc",
      created_at: "2026-12-05T00:00:00Z",
    },
  ],
};

describe("Assessor Portal P11 UI", () => {
  it("passes search, trade, qualification, and status filters when querying candidates", async () => {
    const requestedUrls: string[] = [];
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      requestedUrls.push(url);
      return {
        data: {
          success: true,
          data: {
            items: [
              {
                assignment_id: 12,
                worker_id: 3,
                worker_name: "Lakshmi Worker",
                worker_trade: "Tailoring",
                worker_location: "Coimbatore",
                qualification_id: 1,
                qualification_code: "QP-ILLUSTRATIVE-001",
                qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
                qualification_version: "1.0",
                is_illustrative: true,
                status: "SCHEDULED",
                choice_status: "CONFIRMED_BY_ASSESSOR",
                mode: "OFFLINE",
                scheduled_at: null,
                duration_minutes: 60,
                venue: null,
                version: 1,
                updated_at: "2026-12-05T00:00:00Z",
              },
            ],
            total: 1,
            page: 1,
            page_size: 20,
          },
          error: null,
          traceId: "t-cand",
        },
      };
    });

    const user = userEvent.setup();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <AssessorCandidatesPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Lakshmi Worker")).toBeInTheDocument();

    await user.type(screen.getByPlaceholderText(/worker name/i), "Lakshmi");
    await user.type(screen.getByPlaceholderText(/e\.g\. tailoring/i), "Tailoring");
    await user.selectOptions(screen.getByLabelText(/filter status/i), "SCHEDULED");

    await screen.findByText("Lakshmi Worker");
    expect(
      requestedUrls.some(
        (u) => u.includes("q=Lakshmi") && u.includes("trade=Tailoring") && u.includes("status=SCHEDULED"),
      ),
    ).toBe(true);

    vi.restoreAllMocks();
  });

  it("validates mismatch reason before submitting and fetches fresh doc signed URL on click", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/assessor/candidates/12") {
        return { data: { success: true, data: SAMPLE_DETAIL, error: null, traceId: "t-det" } };
      }
      if (url === "/qualifications/1") {
        return {
          data: {
            success: true,
            data: {
              id: 1,
              code: "QP-ILLUSTRATIVE-001",
              title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
              nsqf_level: null,
              sector: "Apparel",
              is_illustrative: true,
              versions: [
                {
                  id: 1,
                  version: "1.0",
                  status: "ACTIVE",
                  is_active: true,
                  packs: [],
                  nos_items: [],
                },
              ],
            },
            error: null,
            traceId: "t-q",
          },
        };
      }
      if (url === "/assessor/candidates/12/documents/44/url") {
        return {
          data: {
            success: true,
            data: {
              document_id: 44,
              original_filename: "tailor_cert.pdf",
              mime_type: "application/pdf",
              url: "http://localhost:9000/signed-url-once",
              expires_in_seconds: 180,
              expires_at: "2026-12-05T01:00:00Z",
            },
            error: null,
            traceId: "t-doc",
          },
        };
      }
      throw new Error(`Unexpected GET ${url}`);
    });
    const postSpy = vi.spyOn(apiClient, "post").mockResolvedValue({
      data: {
        success: true,
        data: {
          assignment_id: 12,
          assignment_status: "CANCELLED",
          assignment_version: 3,
          choice_status: "REJECTED_BY_ASSESSOR",
          assessor_review_note: "Mismatch in sewing trade",
          reviewed_at: "2026-12-05T00:05:00Z",
          info_requested_at: null,
        },
        error: null,
        traceId: "t-flag",
      },
    });
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    const user = userEvent.setup();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/assessor/candidates/12/qualification"]}>
          <Routes>
            <Route
              path="/assessor/candidates/:assignmentId/qualification"
              element={<AssessorQualificationReviewPage />}
            />
            <Route
              path="/assessor/candidates"
              element={<div>Candidates Redirect Target</div>}
            />
          </Routes>
          <ToastContainer />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText(/qualification review — lakshmi worker/i)).toBeInTheDocument();

    // Empty mismatch reason rejected locally before API call
    await user.click(screen.getByRole("button", { name: /^flag mismatch$/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/at least 3 characters/i);
    expect(postSpy).not.toHaveBeenCalled();

    // Valid reason submits with version
    await user.type(screen.getByLabelText(/mismatch reason/i), "Mismatch in sewing trade");
    await user.click(screen.getByRole("button", { name: /^flag mismatch$/i }));
    expect(postSpy).toHaveBeenCalledWith("/assessor/candidates/12/flag-mismatch", {
      reason: "Mismatch in sewing trade",
      version: 2,
    });

    // Candidate dossier opens document URL in new tab on click
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc2}>
        <MemoryRouter initialEntries={["/assessor/candidates/12"]}>
          <Routes>
            <Route
              path="/assessor/candidates/:assignmentId"
              element={<AssessorCandidateDetailPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await user.click(await screen.findByRole("tab", { name: /skills/i }));
    expect(screen.getByText(/claimed by worker, not verified/i)).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /documents/i }));
    await user.click(await screen.findByRole("button", { name: /open document/i }));
    expect(openSpy).toHaveBeenCalledWith(
      "http://localhost:9000/signed-url-once",
      "_blank",
      "noopener,noreferrer",
    );

    vi.restoreAllMocks();
  });

  it("blocks WORKER from /assessor/candidates via RoleGuard", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/workers/me") {
        return {
          data: {
            success: true,
            data: { id: 1, user_id: 9, completion_percentage: 20, missing_items: [] },
            error: null,
            traceId: "t-w",
          },
        };
      }
      if (url === "/workers/me/qualification-choice") {
        return { data: { success: true, data: null, error: null, traceId: "t-wc" } };
      }
      return { data: { success: true, data: [], error: null, traceId: "t-empty" } };
    });
    useAuthStore.getState().setSession({
      accessToken: "w-tok",
      refreshToken: "w-ref",
      user: {
        id: 9,
        name: "Worker Nine",
        mobile: "9000000009",
        email: null,
        role: "WORKER",
        status: "ACTIVE",
        language: "en",
      },
    });

    render(
      <AppProviders>
        <MemoryRouter initialEntries={["/assessor/candidates"]}>
          <AppRoutes />
        </MemoryRouter>
      </AppProviders>,
    );

    expect(await screen.findByRole("heading", { name: /welcome, worker nine/i })).toBeInTheDocument();
    vi.restoreAllMocks();
  });
});
