import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AssessorSkillGapReviewPage } from "../features/assessor/AssessorSkillGapReviewPage";
import { WorkerSkillGapsPage } from "../features/worker/WorkerSkillGapsPage";
import { apiClient } from "../services/apiClient";

function buildAssessorResponse(overrides: Record<string, unknown> = {}) {
  return {
    assignment_id: 42,
    assignment_status: "UNDER_REVIEW",
    qualification_code: "QP-ILLUSTRATIVE-001",
    qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
    qualification_version: "1.0",
    runs: [
      {
        id: 7,
        assignment_id: 42,
        run_number: 1,
        status: "DRAFT",
        engine_version: "skill-gap-rules-v1.0",
        input_fingerprint: "abc123",
        total_criteria: 3,
        demonstrated_count: 1,
        partially_demonstrated_count: 0,
        gap_identified_count: 1,
        pending_verification_count: 1,
        data_quality_warning_count: 1,
        generated_at: "2026-12-07T06:00:00Z",
        approved_at: null,
        returned_at: null,
      },
    ],
    latest_run: {
      id: 7,
      assignment_id: 42,
      assignment_status: "UNDER_REVIEW",
      worker_id: 9,
      qualification_id: 1,
      qualification_version_id: 1,
      qualification_version: "1.0",
      qualification_code: "QP-ILLUSTRATIVE-001",
      qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
      run_number: 1,
      status: "DRAFT",
      engine_version: "skill-gap-rules-v1.0",
      input_fingerprint: "abc123",
      generated_by: 5,
      generated_at: "2026-12-07T06:00:00Z",
      approved_by: null,
      approved_at: null,
      approval_comment: null,
      acknowledge_pending: false,
      returned_by: null,
      returned_at: null,
      return_comment: null,
      disclaimer: "This is not a certificate and not a pass/fail decision.",
      summary: {
        total_criteria: 3,
        demonstrated_count: 1,
        partially_demonstrated_count: 0,
        gap_identified_count: 1,
        pending_verification_count: 1,
        data_quality_warning_count: 1,
        critical_items: [
          {
            criterion_id: 102,
            criterion_code: "PC-SAF-01",
            nos_code: "NOS-02",
            status: "GAP_IDENTIFIED",
            is_mandatory: true,
            is_safety_critical: true,
            critical_reason:
              "Safety-critical item PC-SAF-01 was not demonstrated (GAP_IDENTIFIED); Rule X-24.",
          },
        ],
        nos_summaries: [
          {
            nos_id: 1,
            nos_code: "NOS-01",
            nos_title: "Garment Measurement",
            total_criteria: 2,
            demonstrated_count: 1,
            partially_demonstrated_count: 0,
            gap_identified_count: 0,
            pending_verification_count: 1,
          },
          {
            nos_id: 2,
            nos_code: "NOS-02",
            nos_title: "Workplace Safety",
            total_criteria: 1,
            demonstrated_count: 0,
            partially_demonstrated_count: 0,
            gap_identified_count: 1,
            pending_verification_count: 0,
          },
        ],
      },
      results: [
        {
          id: 1,
          run_id: 7,
          criterion_id: 101,
          criterion_code: "PC-MEAS-01",
          criterion_description: "Measure fabric dimensions accurately",
          nos_id: 1,
          nos_code: "NOS-01",
          nos_title: "Garment Measurement",
          scoring_type: "NUMERIC",
          status: "DEMONSTRATED",
          is_mandatory: true,
          is_safety_critical: false,
          critical: false,
          critical_reason: null,
          data_quality_warning: null,
          required_level: "3.00",
          assessed_score: "4.00",
          assessed_outcome: null,
          rubric_level_label: "Proficient",
          verified_evidence_ids: [801],
          worker_reason_code: "DEMONSTRATED_MEETS_STANDARD",
          explanation: "Criterion PC-MEAS-01 scored 4.00, meeting required level 3.00.",
        },
        {
          id: 2,
          run_id: 7,
          criterion_id: 102,
          criterion_code: "PC-SAF-01",
          criterion_description: "Follow needle guard safety procedure",
          nos_id: 2,
          nos_code: "NOS-02",
          nos_title: "Workplace Safety",
          scoring_type: "PASS_FAIL",
          status: "GAP_IDENTIFIED",
          is_mandatory: true,
          is_safety_critical: true,
          critical: true,
          critical_reason:
            "Safety-critical item PC-SAF-01 was not demonstrated (GAP_IDENTIFIED); Rule X-24.",
          data_quality_warning: null,
          required_level: null,
          assessed_score: null,
          assessed_outcome: "FAIL",
          rubric_level_label: null,
          verified_evidence_ids: [802],
          worker_reason_code: "GAP_BELOW_STANDARD",
          explanation: "Criterion PC-SAF-01 recorded FAIL.",
        },
        {
          id: 3,
          run_id: 7,
          criterion_id: 103,
          criterion_code: "PC-MEAS-02",
          criterion_description: "Record allowance measurements",
          nos_id: 1,
          nos_code: "NOS-01",
          nos_title: "Garment Measurement",
          scoring_type: "NUMERIC",
          status: "PENDING_VERIFICATION",
          is_mandatory: false,
          is_safety_critical: false,
          critical: false,
          critical_reason: null,
          data_quality_warning: "Numeric criterion PC-MEAS-02 is missing required_level.",
          required_level: null,
          assessed_score: "3.00",
          assessed_outcome: null,
          rubric_level_label: null,
          verified_evidence_ids: [803],
          worker_reason_code: "PENDING_RUBRIC_DATA_ISSUE",
          explanation: "Missing required_level warning.",
        },
      ],
    },
    ...overrides,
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

describe("P18 Skill-gap detection UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders rule-based skill-gap review for assessor with critical items, warnings, return, and approve", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/assessments/42/skill-gaps") {
        return { data: { data: buildAssessorResponse() } };
      }
      return { data: { data: [] } };
    });
    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => {
      if (url === "/skill-gaps/runs/7/approve") {
        return {
          data: {
            data: {
              ...buildAssessorResponse().latest_run,
              status: "APPROVED",
              assignment_status: "GAP_ANALYSIS_DONE",
              acknowledge_pending: true,
            },
          },
        };
      }
      return { data: { data: buildAssessorResponse().latest_run } };
    });

    renderWithQuery(
      <AssessorSkillGapReviewPage />,
      "/assessor/candidates/42/gaps",
      "/assessor/candidates/:assignmentId/gaps",
    );

    expect(
      await screen.findByText(/Rule-based skill-gap analysis \(no AI consent required/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText("This is not a certificate and not a pass/fail decision."),
    ).toBeInTheDocument();
    expect(screen.getByText("Critical Items (1)")).toBeInTheDocument();
    expect(
      screen.getByText(/Numeric criterion PC-MEAS-02 is missing required_level\./i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("checkbox"));
    await user.type(screen.getByRole("textbox"), "Pending item acknowledged for review");
    await user.click(screen.getByRole("button", { name: /Approve & Release to Worker/i }));

    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith("/skill-gaps/runs/7/approve", {
        acknowledge_pending: true,
        comment: "Pending item acknowledged for review",
      });
    });
  });

  it("renders neutral worker skill-gap summary without scores or percentages", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValueOnce({
      data: {
        data: [
          {
            assignment_id: 42,
            qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
            approved_at: "2026-12-07T06:00:00Z",
            disclaimer: "This is not a certificate and not a pass/fail decision.",
            nos_groups: [
              {
                nos_id: 1,
                nos_title: "Garment Measurement",
                items: [
                  {
                    criterion_id: 101,
                    criterion_description: "Measure fabric dimensions accurately",
                    status: "DEMONSTRATED",
                    status_label: "Shown",
                    is_required_item: true,
                    worker_reason:
                      "Verified practical work and evidence met the standard for this skill.",
                  },
                  {
                    criterion_id: 103,
                    criterion_description: "Record allowance measurements",
                    status: "PENDING_VERIFICATION",
                    status_label: "Awaiting evidence or review",
                    is_required_item: false,
                    worker_reason:
                      "Supporting evidence for this skill item is awaiting verification.",
                  },
                ],
              },
            ],
          },
        ],
      },
    });

    renderWithQuery(<WorkerSkillGapsPage />, "/worker/gaps", "/worker/gaps");

    expect(
      await screen.findByText("Tailoring & Garment Stitching (ILLUSTRATIVE)"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("This is not a certificate and not a pass/fail decision."),
    ).toBeInTheDocument();
    expect(screen.getByText("Shown")).toBeInTheDocument();
    expect(screen.getByText("Awaiting evidence or review")).toBeInTheDocument();
    expect(screen.getByText("Required item")).toBeInTheDocument();
  });

  it("shows empty state when worker has no approved skill-gap report yet", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValueOnce({
      data: { data: [] },
    });

    renderWithQuery(<WorkerSkillGapsPage />, "/worker/gaps", "/worker/gaps");

    expect(
      await screen.findByText(/No approved competency and skill summary is available yet/i),
    ).toBeInTheDocument();
  });
});
