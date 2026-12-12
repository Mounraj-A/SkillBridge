import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AdminTrainingPage } from "../features/admin/training/AdminTrainingPage";
import { AssessorTrainingReviewPage } from "../features/assessor/AssessorTrainingReviewPage";
import { WorkerTrainingPage } from "../features/worker/WorkerTrainingPage";
import { apiClient } from "../services/apiClient";

function buildAssessorPlanResponse() {
  return {
    assignment_id: 55,
    assignment_status: "GAP_ANALYSIS_DONE",
    qualification_code: "QP-ILLUSTRATIVE-001",
    qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
    has_approved_gap_run: true,
    plans: [
      {
        id: 11,
        assignment_id: 55,
        plan_number: 1,
        status: "DRAFT",
        skill_gap_run_id: 9,
        generated_at: "2026-12-07T07:00:00Z",
        generated_on_ist: "2026-12-07",
        reviewed_at: null,
      },
    ],
    latest_plan: {
      id: 11,
      assignment_id: 55,
      assignment_status: "GAP_ANALYSIS_DONE",
      worker_id: 4,
      skill_gap_run_id: 9,
      qualification_code: "QP-ILLUSTRATIVE-001",
      qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
      plan_number: 1,
      status: "DRAFT",
      generated_by: 2,
      generated_at: "2026-12-07T07:00:00Z",
      generated_on_ist: "2026-12-07",
      reviewed_by: null,
      reviewed_at: null,
      approval_comment: null,
      engine_version: "training-rules-v1.0",
      input_fingerprint: "fp-p19",
      disclaimer: "This is not a certificate and not a pass/fail decision.",
      summary: {
        total_recommended_hours: "8.00",
        full_programme_hours: "120.00",
        training_saved_hours: "112.00",
        uncovered_gaps: [
          {
            criterion_id: 301,
            criterion_code: "PC-OPER-01",
            criterion_description: "Operate overlock machine safely",
            nos_code: "NOS-ILLUSTRATIVE-03",
            gap_status: "GAP_IDENTIFIED",
            critical: false,
            reason: "No approved module available",
          },
        ],
        data_quality_warnings: [],
        unavailable_modules: [],
      },
      recommendations: [
        {
          id: 901,
          plan_id: 11,
          module_id: 21,
          module_revision: 1,
          module_code: "TM-ILL-MEAS-01",
          module_title: "Fabric measurement (ILLUSTRATIVE)",
          module_description: "Learn body and garment measurements.",
          duration_hours: "8.00",
          mode: "CLASSROOM",
          languages: ["en", "ta"],
          provider_id: 1,
          provider_name: "Illustrative Training Centre",
          provider_city: "Coimbatore",
          provider_contact_email: "admin-only@example.com",
          prerequisites_text: null,
          prerequisite_module_codes: [],
          availability_note: "Morning batch",
          seats_available: 12,
          next_start_date: "2026-12-20",
          resource_url: null,
          covers: [
            {
              criterion_id: 101,
              criterion_code: "PC-MEAS-01",
              criterion_description: "Measure garment dimensions accurately",
              nos_code: "NOS-ILLUSTRATIVE-01",
              gap_status: "GAP_IDENTIFIED",
              critical: false,
              relevance_weight: 5,
            },
          ],
          rank: 1,
          reasons: [
            {
              code: "COVERS_IDENTIFIED_GAP",
              label: "Addresses identified skill gap",
              detail: "Targets a skill not yet demonstrated in the practical session.",
            },
          ],
          decision: "PENDING",
          decision_reason: null,
          decided_by: null,
          decided_at: null,
          alternative_of: null,
          is_alternative: false,
          is_assessor_suggested: false,
          is_unmapped_suggestion: false,
          prerequisite_of_module_codes: [],
        },
      ],
    },
  };
}

function renderWithQuery(ui: React.ReactElement, routePath: string, routePattern: string) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[routePath]}>
        <Routes>
          <Route path={routePattern} element={ui} />
        </Routes>
        <ToastContainer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("P19 Training Catalogue & Recommendations UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders assessor training review, validates reject reason, approves, and submits plan", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/assessments/55/training-plan") {
        return { data: { data: buildAssessorPlanResponse() } };
      }
      if (url === "/training/modules/eligible") {
        return { data: { data: [] } };
      }
      return { data: { data: { items: [], total: 0, page: 1, page_size: 20 } } };
    });

    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => {
      if (url === "/training/recommendations/901/decide") {
        return {
          data: {
            data: {
              ...buildAssessorPlanResponse().latest_plan.recommendations[0],
              decision: "REJECTED",
              decision_reason: "Already arranged bench coaching",
            },
          },
        };
      }
      if (url === "/training/plans/11/approve") {
        return {
          data: {
            data: {
              ...buildAssessorPlanResponse().latest_plan,
              status: "APPROVED",
            },
          },
        };
      }
      return { data: { data: buildAssessorPlanResponse().latest_plan } };
    });

    renderWithQuery(
      <AssessorTrainingReviewPage />,
      "/assessor/candidates/55/training",
      "/assessor/candidates/:assignmentId/training",
    );

    expect(await screen.findByText("Fabric measurement (ILLUSTRATIVE)")).toBeInTheDocument();
    expect(screen.getByText("112.00 h")).toBeInTheDocument();
    expect(screen.getByText("Uncovered Gaps")).toBeInTheDocument();
    expect(screen.getByText("No approved module available")).toBeInTheDocument();

    // Reject with reason
    await user.click(screen.getByRole("button", { name: /^Reject$/i }));
    await user.type(
      screen.getByPlaceholderText(/Enter plain-text reason/i),
      "Already arranged bench coaching",
    );
    await user.click(screen.getByRole("button", { name: /Confirm Reject/i }));

    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith("/training/recommendations/901/decide", {
        decision: "REJECTED",
        reason: "Already arranged bench coaching",
      });
    });

    await user.click(screen.getByRole("button", { name: /Approve Plan & Notify Worker/i }));
    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith("/training/plans/11/approve", {
        comment: undefined,
      });
    });
  });

  it("renders worker waiting state before approval and approved cards after approval", async () => {
    vi.spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: { data: null } })
      .mockResolvedValueOnce({
        data: {
          data: {
            assignment_id: 55,
            qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
            approved_at: "2026-12-07T07:30:00Z",
            message: "Suggested training to help you show your skills.",
            disclaimer: "This is not a certificate and not a pass/fail decision.",
            total_recommended_hours: "8.00",
            training_saved_hours: "112.00",
            training_saved_is_estimate: true,
            modules: [
              {
                title: "Fabric measurement (ILLUSTRATIVE)",
                description: "Learn body and garment measurements.",
                duration_hours: "8.00",
                mode: "CLASSROOM",
                languages: ["en", "ta"],
                provider_name: "Illustrative Training Centre",
                provider_city: "Coimbatore",
                prerequisites_text: "None",
                prerequisite_titles: [],
                availability_note: "Morning batch",
                resource_url: null,
                headline: "Suggested training to help you show this skill",
                addressed_skills: ["Measure garment dimensions accurately"],
                reason: "Suggested training to help you show this skill.",
              },
            ],
            uncovered_skills: [
              {
                criterion_description: "Operate overlock machine safely",
                note: "No training module is currently suggested for this skill.",
              },
            ],
          },
        },
      });

    const first = renderWithQuery(<WorkerTrainingPage />, "/worker/training", "/worker/training");
    expect(
      await screen.findByText(/Your suggested training is not ready yet/i),
    ).toBeInTheDocument();
    first.unmount();

    renderWithQuery(<WorkerTrainingPage />, "/worker/training", "/worker/training");
    expect(await screen.findByText("Fabric measurement (ILLUSTRATIVE)")).toBeInTheDocument();
    expect(
      screen.getByText(/Estimated training hours saved: ~112\.00 h/i),
    ).toBeInTheDocument();
    expect(screen.getByText("Measure garment dimensions accurately")).toBeInTheDocument();
    expect(screen.getByText(/No training module is currently suggested/i)).toBeInTheDocument();
  });

  it("renders admin catalogue and highlights mappings needing attention", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.startsWith("/admin/training/providers")) {
        return {
          data: {
            data: {
              items: [
                {
                  id: 1,
                  name: "Illustrative Centre",
                  contact_email: null,
                  location: "Coimbatore",
                  region: "Tamil Nadu",
                  website: null,
                  active: true,
                  is_illustrative: true,
                  created_at: "2026-12-07T00:00:00Z",
                  updated_at: "2026-12-07T00:00:00Z",
                },
              ],
              total: 1,
              page: 1,
              page_size: 100,
            },
          },
        };
      }
      if (url.startsWith("/admin/training/modules")) {
        return {
          data: {
            data: {
              items: [
                {
                  id: 21,
                  code: "TM-ILL-MEAS-01",
                  revision: 1,
                  is_latest: true,
                  title: "Fabric measurement (ILLUSTRATIVE)",
                  description: "Learn measurements",
                  duration_hours: "8.00",
                  mode: "CLASSROOM",
                  languages: ["en", "ta"],
                  provider_id: 1,
                  provider_name: "Illustrative Centre",
                  provider_location: "Coimbatore",
                  provider_active: true,
                  location: "Coimbatore",
                  prerequisites_text: null,
                  prerequisite_module_codes: [],
                  seats_available: 10,
                  next_start_date: null,
                  availability_note: null,
                  resource_url: null,
                  active: true,
                  is_illustrative: true,
                  referenced_by_plan: false,
                  created_at: "2026-12-07T00:00:00Z",
                  updated_at: "2026-12-07T00:00:00Z",
                },
              ],
              total: 1,
              page: 1,
              page_size: 100,
            },
          },
        };
      }
      if (url.startsWith("/admin/training/mappings")) {
        return {
          data: {
            data: {
              items: [
                {
                  id: 5,
                  module_code: "TM-ILL-MEAS-01",
                  module_title: "Fabric measurement (ILLUSTRATIVE)",
                  qualification_code: "QP-ILLUSTRATIVE-001",
                  nos_code: "NOS-MISSING",
                  criterion_code: "PC-BAD",
                  relevance_weight: 4,
                  note: null,
                  active: true,
                  needs_attention: true,
                  attention_reason:
                    "NOS code 'NOS-MISSING' does not exist in active version of 'QP-ILLUSTRATIVE-001'.",
                  created_at: "2026-12-07T00:00:00Z",
                  updated_at: "2026-12-07T00:00:00Z",
                },
              ],
              total: 1,
              page: 1,
              page_size: 100,
            },
          },
        };
      }
      if (url.startsWith("/admin/training/coverage")) {
        return {
          data: { data: { items: [], uncovered_count: 0, data_quality_warnings: [] } },
        };
      }
      return { data: { data: [] } };
    });

    renderWithQuery(<AdminTrainingPage />, "/admin/training", "/admin/training");

    expect(await screen.findByText("TM-ILL-MEAS-01")).toBeInTheDocument();
    expect(screen.getByText("ILLUSTRATIVE")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /Mappings/i }));
    expect(await screen.findByText("Needs attention")).toBeInTheDocument();
    expect(
      screen.getByText(/NOS code 'NOS-MISSING' does not exist in active version/i),
    ).toBeInTheDocument();
  });
});
