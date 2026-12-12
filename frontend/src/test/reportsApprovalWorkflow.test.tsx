import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AssessorReportPage } from "../features/reports/AssessorReportPage";
import { PublicVerifyPage } from "../features/reports/PublicVerifyPage";
import { ReviewerDecisionPage } from "../features/reports/ReviewerDecisionPage";
import { WorkerReportsPage } from "../features/reports/WorkerReportsPage";
import * as reportsApi from "../features/reports/api";
import "../i18n";
import { apiClient } from "../services/apiClient";

function renderWithRouter(ui: React.ReactElement, initialPath: string, routePath: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialPath]}>
        <ToastContainer />
        <Routes>
          <Route path={routePath} element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const SAMPLE_REVIEWER_SNAPSHOT: reportsApi.ReviewerSnapshotPayload = {
  disclaimer:
    "This report supports the official decision. It is not a certificate and not a pass/fail decision.",
  authority_notice: "AI never decides.",
  worker_display_name: "Lakshmi Narayanan",
  worker_trade: "Tailoring",
  qualification: {
    qualification_id: 1,
    code: "QP-TAILOR-01",
    title: "Tailoring & Garment Stitching",
    version_id: 1,
    version: "1.0",
    nsqf_level: 3,
    is_illustrative: true,
  },
  assessment: {
    assignment_id: 10,
    mode: "HYBRID",
    venue: "Coimbatore Center",
    scheduled_at: "2026-12-08T09:00:00Z",
    started_at: "2026-12-08T09:05:00Z",
    submitted_at: "2026-12-08T10:00:00Z",
    assessor_display_name: "Karthik Assessor",
  },
  gap_summary: {
    gap_run_id: 4,
    run_number: 1,
    engine_version: "p18-v1",
    approved_at: "2026-12-08T11:00:00Z",
    acknowledge_pending: false,
    approval_comment: "Verified practical work.",
    total_criteria: 2,
    demonstrated_count: 1,
    partially_demonstrated_count: 1,
    gap_identified_count: 0,
    pending_verification_count: 0,
    data_quality_warning_count: 0,
  },
  criteria: [
    {
      criterion_id: 101,
      criterion_code: "PC-01",
      criterion_description: "Overlock seam stitching",
      nos_id: 11,
      nos_code: "NOS-01",
      nos_title: "Garment Stitching",
      scoring_type: "NUMERIC",
      mandatory: true,
      safety_critical: false,
      required_item: true,
      recorded_score: "4.00",
      recorded_outcome: null,
      rubric_level_label: "Proficient",
      competency_status: "DEMONSTRATED",
      reason: "Meets tolerance.",
      data_quality_warning: null,
      verified_evidence_refs: [
        {
          evidence_id: 901,
          evidence_type: "VIDEO",
          verification_status: "VERIFIED",
          verified_at: "2026-12-08T10:30:00Z",
        },
      ],
    },
  ],
  observations: [
    {
      observation_id: 501,
      task_id: 1,
      criterion_id: 101,
      text: "Good seam consistency.",
      created_at: "2026-12-08T09:40:00Z",
    },
  ],
  observations_truncated: false,
  training_recommendations: [],
  approval_history: [],
  decision_summary: null,
};

describe("P23 Reports & Approval Workflow UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("enforces assessor acknowledgement before submit and hides presigned URLs from DOM", async () => {
    const user = userEvent.setup();
    let submitted = false;
    const submitSpy = vi.fn().mockImplementation(async () => {
      submitted = true;
      return {
        data: {
          data: {
            id: 25,
            assignment_id: 10,
            assignment_status: "AWAITING_FINAL_DECISION",
            version: 1,
            status: "SUBMITTED",
            pdf_status: "READY",
            failure_reason: null,
            content_hash: "a".repeat(64),
            pdf_sha256: "b".repeat(64),
            worker_pdf_sha256: null,
            template_version: "p23-report-v1",
            engine_version: "p23-v1",
            generated_at: "2026-12-09T06:00:00Z",
            submitted_at: "2026-12-09T06:05:00Z",
            submission_acknowledged: true,
            awaiting_reviewer_assignment: true,
            decision: null,
            disclaimer:
              "This report supports the official decision. It is not a certificate and not a pass/fail decision.",
            source_ids: {},
            reviewer_snapshot: SAMPLE_REVIEWER_SNAPSHOT,
            assigned_reviewers: [],
          },
        },
      };
    });

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.startsWith("/assessor/candidates")) {
        return { data: { data: { items: [], total: 0, page: 1, page_size: 20 } } };
      }
      if (url === "/reports/assessments/10") {
        return {
          data: {
            data: {
              assignment_id: 10,
              assignment_status: submitted ? "AWAITING_FINAL_DECISION" : "GAP_ANALYSIS_DONE",
              has_approved_gap_run: true,
              latest_report: {
                id: 25,
                assignment_id: 10,
                assignment_status: submitted ? "AWAITING_FINAL_DECISION" : "GAP_ANALYSIS_DONE",
                version: 1,
                status: submitted ? "SUBMITTED" : "DRAFT",
                pdf_status: "READY",
                failure_reason: null,
                content_hash: "a".repeat(64),
                pdf_sha256: "b".repeat(64),
                worker_pdf_sha256: null,
                template_version: "p23-report-v1",
                engine_version: "p23-v1",
                generated_at: "2026-12-09T06:00:00Z",
                submitted_at: submitted ? "2026-12-09T06:05:00Z" : null,
                submission_acknowledged: submitted,
                awaiting_reviewer_assignment: submitted,
                decision: null,
                disclaimer:
                  "This report supports the official decision. It is not a certificate and not a pass/fail decision.",
                source_ids: {},
                reviewer_snapshot: SAMPLE_REVIEWER_SNAPSHOT,
                assigned_reviewers: [],
              },
              history: [],
            },
          },
        };
      }
      throw new Error(`Unexpected GET ${url}`);
    });
    vi.spyOn(apiClient, "post").mockImplementation(async (url: string, body?: unknown) => {
      if (url === "/reports/25/submit") return submitSpy(body);
      throw new Error(`Unexpected POST ${url}`);
    });

    const view = renderWithRouter(
      <AssessorReportPage />,
      "/assessor/candidates/10/reports",
      "/assessor/candidates/:assignmentId/reports",
    );

    expect(
      await screen.findByText(/This report supports the official decision/i),
    ).toBeInTheDocument();
    expect(screen.getByText("a".repeat(64))).toBeInTheDocument();
    expect(view.container.innerHTML).not.toContain("X-Amz-Signature");

    const submitBtn = screen.getByRole("button", { name: /Acknowledge & Submit Report/i });
    expect(submitBtn).toBeDisabled();

    const ackBox = screen.getByRole("checkbox");
    await user.click(ackBox);
    expect(submitBtn).toBeEnabled();

    await user.click(submitBtn);
    await waitFor(() => expect(submitSpy).toHaveBeenCalledTimes(1));
  });

  it("validates reviewer internal comment, shows COI notice and exact worker preview before confirming", async () => {
    const user = userEvent.setup();
    const decideSpy = vi.fn().mockResolvedValue({
      data: {
        data: {
          id: 25,
          assignment_id: 10,
          assignment_status: "REASSESSMENT_REQUIRED",
          version: 1,
          status: "FINAL",
          pdf_status: "READY",
          failure_reason: null,
          content_hash: "a".repeat(64),
          pdf_sha256: "b".repeat(64),
          worker_pdf_sha256: "c".repeat(64),
          template_version: "p23-report-v1",
          engine_version: "p23-v1",
          generated_at: "2026-12-09T06:00:00Z",
          submitted_at: "2026-12-09T06:05:00Z",
          submission_acknowledged: true,
          awaiting_reviewer_assignment: false,
          decision: {
            id: 1,
            report_id: 25,
            assignment_id: 10,
            decision: "REASSESSMENT_REQUIRED",
            comment: "Guard clearance incomplete",
            comment_for_worker: "Please adjust overlock guard alignment.",
            decided_by: 99,
            decided_at: "2026-12-09T06:10:00Z",
            decider_role: "AWARDING_REVIEWER",
          },
          disclaimer:
            "This report supports the official decision. It is not a certificate and not a pass/fail decision.",
          source_ids: {},
          reviewer_snapshot: SAMPLE_REVIEWER_SNAPSHOT,
          assigned_reviewers: [],
        },
      },
    });

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/reports/25") {
        return {
          data: {
            data: {
              id: 25,
              assignment_id: 10,
              assignment_status: "AWAITING_FINAL_DECISION",
              version: 1,
              status: "SUBMITTED",
              pdf_status: "READY",
              failure_reason: null,
              content_hash: "a".repeat(64),
              pdf_sha256: "b".repeat(64),
              worker_pdf_sha256: null,
              template_version: "p23-report-v1",
              engine_version: "p23-v1",
              generated_at: "2026-12-09T06:00:00Z",
              submitted_at: "2026-12-09T06:05:00Z",
              submission_acknowledged: true,
              awaiting_reviewer_assignment: false,
              decision: null,
              disclaimer:
                "This report supports the official decision. It is not a certificate and not a pass/fail decision.",
              source_ids: {},
              reviewer_snapshot: SAMPLE_REVIEWER_SNAPSHOT,
              assigned_reviewers: [],
            },
          },
        };
      }
      throw new Error(`Unexpected GET ${url}`);
    });
    vi.spyOn(apiClient, "post").mockImplementation(async (url: string, body?: unknown) => {
      if (url === "/reports/25/decision") return decideSpy(body);
      throw new Error(`Unexpected POST ${url}`);
    });

    renderWithRouter(
      <ReviewerDecisionPage />,
      "/reviewer/reports/25",
      "/reviewer/reports/:reportId",
    );

    expect(await screen.findByText(/Conflict-of-interest rule/i)).toBeInTheDocument();
    await user.click(screen.getByLabelText(/Reassessment Required/i));
    await user.click(screen.getByRole("button", { name: /Review & Confirm Decision/i }));

    expect(
      await screen.findByText(/An internal reviewer comment is required/i),
    ).toBeInTheDocument();

    await user.type(
      screen.getByLabelText(/Internal Reviewer Comment/i),
      "Guard clearance incomplete",
    );
    await user.type(
      screen.getByLabelText(/Message for Worker/i),
      "Please adjust overlock guard alignment.",
    );

    // Exact Worker View Preview shows worker message immediately
    expect(screen.getByText("Exact Worker View Preview")).toBeInTheDocument();
    expect(
      screen.getAllByText("Please adjust overlock guard alignment.").length,
    ).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByRole("button", { name: /Review & Confirm Decision/i }));
    await user.click(await screen.findByRole("button", { name: /Record Final Decision/i }));

    await waitFor(() => expect(decideSpy).toHaveBeenCalledTimes(1));
  });

  it("renders worker waiting state before decision and neutral worker-safe report after decision", async () => {
    const getSpy = vi.spyOn(apiClient, "get");
    getSpy.mockImplementation(async (url: string) => {
      if (url === "/workers/me/reports") {
        return { data: { data: [] } };
      }
      if (url === "/workers/me/assessments") {
        return {
          data: {
            data: [
              {
                id: 10,
                status: "AWAITING_FINAL_DECISION",
                approval_status_label: "Awaiting decision",
                mode: "HYBRID",
                scheduled_at: null,
                duration_minutes: 60,
                venue: null,
                instructions: null,
                qualification_code: "QP-TAILOR-01",
                qualification_title: "Tailoring & Garment Stitching",
                qualification_version: "1.0",
                is_illustrative: true,
                assessor_display_name: "Karthik",
                tasks: [],
                updated_at: "2026-12-09T06:00:00Z",
              },
            ],
          },
        };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    const first = renderWithRouter(<WorkerReportsPage />, "/worker/reports", "/worker/reports");
    expect(await screen.findByText(/Awaiting decision/i)).toBeInTheDocument();
    first.unmount();

    getSpy.mockImplementation(async (url: string) => {
      if (url === "/workers/me/reports") {
        return {
          data: {
            data: [
              {
                report_id: 25,
                assignment_id: 10,
                version: 1,
                qualification_title: "Tailoring & Garment Stitching",
                qualification_version: "1.0",
                is_illustrative: true,
                decision: "APPROVED",
                neutral_decision_label:
                  "Your assessor and the awarding body have recorded: Approved",
                decided_at: "2026-12-09T06:20:00Z",
                comment_for_worker: "Well demonstrated workshop practice.",
                worker_snapshot: {
                  disclaimer:
                    "This report supports the official decision. It is not a certificate and not a pass/fail decision.",
                  authority_notice: "AI never decides.",
                  preferred_language: "en",
                  worker_display_name: "Lakshmi Narayanan",
                  worker_trade: "Tailoring",
                  qualification_code: "QP-TAILOR-01",
                  qualification_title: "Tailoring & Garment Stitching",
                  qualification_version: "1.0",
                  is_illustrative: true,
                  nos_groups: [
                    {
                      nos_title: "Garment Stitching",
                      items: [
                        {
                          criterion_description: "Overlock seam stitching",
                          status: "DEMONSTRATED",
                          status_label: "Shown",
                          is_required_item: true,
                          worker_reason: "Practical demonstration met the requirement.",
                        },
                      ],
                    },
                  ],
                  training_titles: ["Pattern Finishing Refresher"],
                  approval_status: {
                    decision: "APPROVED",
                    neutral_decision_label:
                      "Your assessor and the awarding body have recorded: Approved",
                    public_decision_label: "Approved",
                    decided_at: "2026-12-09T06:20:00Z",
                    comment_for_worker: "Well demonstrated workshop practice.",
                  },
                },
                pdf_ready: true,
                disclaimer:
                  "This report supports the official decision. It is not a certificate and not a pass/fail decision.",
              },
            ],
          },
        };
      }
      if (url === "/workers/me/assessments") return { data: { data: [] } };
      throw new Error(`Unexpected GET ${url}`);
    });

    const second = renderWithRouter(<WorkerReportsPage />, "/worker/reports", "/worker/reports");
    expect(
      await screen.findByText(/Your assessor and the awarding body have recorded: Approved/i),
    ).toBeInTheDocument();
    expect(screen.getByText("Well demonstrated workshop practice.")).toBeInTheDocument();
    expect(screen.getByText("Shown")).toBeInTheDocument();
    expect(second.container.textContent).not.toContain("4.00");
    expect(second.container.textContent).not.toContain("EV#");
  });

  it("shows only minimal verification fields on /verify/:token and handles invalid tokens cleanly", async () => {
    const spy = vi.spyOn(reportsApi, "verifyPublicReportToken").mockResolvedValue({
      valid: true,
      report_id: 25,
      version: 1,
      decision_date: "2026-12-09T06:20:00Z",
      qualification_title: "Tailoring & Garment Stitching",
      qualification_version: "1.0",
      neutral_decision_label: "Approved",
      content_hash: "a".repeat(64),
      pdf_sha256: "b".repeat(64),
      worker_pdf_sha256: "c".repeat(64),
      expires_at: "2031-12-09T06:20:00Z",
      disclaimer:
        "This report supports the official decision. It is not a certificate and not a pass/fail decision.",
    });

    const view = renderWithRouter(
      <PublicVerifyPage />,
      "/verify/valid-token-123",
      "/verify/:token",
    );
    expect(await screen.findByText(/Verified Assessment Report Record/i)).toBeInTheDocument();
    expect(screen.getByText("#25 (v1)")).toBeInTheDocument();
    expect(screen.getByText("b".repeat(64))).toBeInTheDocument();
    expect(screen.getByText("c".repeat(64))).toBeInTheDocument();
    expect(view.container.textContent).not.toContain("Lakshmi");
    expect(view.container.textContent).not.toContain("Karthik");
    view.unmount();

    spy.mockRejectedValueOnce(new Error("Verification record not found, expired, or revoked."));
    renderWithRouter(
      <PublicVerifyPage />,
      "/verify/bad-token-999",
      "/verify/:token",
    );
    expect(await screen.findByText(/Verification Record Unavailable/i)).toBeInTheDocument();
  });
});
