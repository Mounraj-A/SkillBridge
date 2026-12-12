import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError, AxiosHeaders } from "axios";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AssessorChecklistPage } from "../features/assessor/AssessorChecklistPage";
import { AssessorStartAssessmentPage } from "../features/assessor/AssessorStartAssessmentPage";
import { apiClient } from "../services/apiClient";

function buildSampleChecklist(overrides?: { needsEvidence?: boolean; scoreAll?: boolean }) {
  return {
    assignment_id: 21,
    status: "IN_PROGRESS",
    version: 3,
    mode: "OFFLINE",
    scheduled_at: "2026-12-05T10:00:00Z",
    started_at: "2026-12-05T10:05:00Z",
    submitted_at: null,
    worker_name: "Lakshmi Worker",
    qualification_id: 1,
    qualification_code: "QP-ILLUSTRATIVE-001",
    qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
    qualification_version_id: 1,
    qualification_version: "1.0",
    is_illustrative: true,
    identity_check: {
      id: 1,
      assignment_id: 21,
      checked_by: 2,
      method: "VISUAL",
      note: "Face confirmed",
      confirmed_at: "2026-12-05T10:05:00Z",
    },
    progress: {
      total_criteria: 3,
      entered_criteria: overrides?.scoreAll ? 3 : 1,
      mandatory_total: 2,
      mandatory_entered: overrides?.scoreAll ? 2 : 0,
      safety_critical_total: 1,
      safety_critical_entered: overrides?.scoreAll ? 1 : 0,
      needs_more_evidence_count: overrides?.needsEvidence ? 1 : 0,
      needs_more_evidence_criteria: overrides?.needsEvidence
        ? [
            {
              criterion_id: 101,
              criterion_code: "PC-MEAS-01",
              nos_code: "NOS-ILLUSTRATIVE-01",
              mandatory: true,
              safety_critical: false,
              description: "Measure body dimensions",
            },
          ]
        : [],
    },
    tasks: [
      {
        id: 10,
        nos_id: 1,
        nos_code: "NOS-ILLUSTRATIVE-01",
        title: "Fabric measurement",
        sort_order: 1,
        task_observations: [],
        criteria: [
          {
            id: 101,
            criterion_code: "PC-MEAS-01",
            description: "Measure body dimensions accurately.",
            scoring_type: "NUMERIC",
            max_score: 5,
            required_level: 3,
            mandatory: true,
            safety_critical: false,
            allowed_outcomes: null,
            sort_order: 1,
            rubric: {
              id: 1,
              title: "Measurement Rubric",
              notes: null,
              levels: [
                {
                  id: 1,
                  label: "Minimal",
                  score_value: 1,
                  outcome_value: null,
                  description: "Basic",
                  sort_order: 1,
                },
                {
                  id: 2,
                  label: "Standard",
                  score_value: 3,
                  outcome_value: null,
                  description: "Accurate",
                  sort_order: 2,
                },
              ],
            },
            result: overrides?.scoreAll
              ? {
                  id: 501,
                  assignment_id: 21,
                  criterion_id: 101,
                  task_id: 10,
                  score: 3,
                  outcome: null,
                  observation: null,
                  is_borderline: false,
                  needs_more_evidence: Boolean(overrides?.needsEvidence),
                  entered_by: 2,
                  version: 1,
                  client_id: null,
                  device_id: null,
                  created_at: "2026-12-05T10:06:00Z",
                  updated_at: "2026-12-05T10:06:00Z",
                }
              : null,
            observations: [],
          },
          {
            id: 102,
            criterion_code: "PC-STITCH-02",
            description: "Overlock seam finishing.",
            scoring_type: "CATEGORICAL",
            max_score: null,
            required_level: null,
            mandatory: false,
            safety_critical: false,
            allowed_outcomes: ["MEETS_STANDARD", "NEEDS_IMPROVEMENT"],
            sort_order: 2,
            rubric: null,
            result: overrides?.scoreAll
              ? {
                  id: 502,
                  assignment_id: 21,
                  criterion_id: 102,
                  task_id: 10,
                  score: null,
                  outcome: "MEETS_STANDARD",
                  observation: null,
                  is_borderline: false,
                  needs_more_evidence: false,
                  entered_by: 2,
                  version: 1,
                  client_id: null,
                  device_id: null,
                  created_at: "2026-12-05T10:06:00Z",
                  updated_at: "2026-12-05T10:06:00Z",
                }
              : null,
            observations: [],
          },
          {
            id: 103,
            criterion_code: "PC-SAFE-01",
            description: "Isolate power before needle change.",
            scoring_type: "PASS_FAIL",
            max_score: null,
            required_level: null,
            mandatory: true,
            safety_critical: true,
            allowed_outcomes: ["PASS", "FAIL"],
            sort_order: 3,
            rubric: null,
            result: overrides?.scoreAll
              ? {
                  id: 503,
                  assignment_id: 21,
                  criterion_id: 103,
                  task_id: 10,
                  score: null,
                  outcome: "PASS",
                  observation: null,
                  is_borderline: false,
                  needs_more_evidence: false,
                  entered_by: 2,
                  version: 1,
                  client_id: null,
                  device_id: null,
                  created_at: "2026-12-05T10:06:00Z",
                  updated_at: "2026-12-05T10:06:00Z",
                }
              : null,
            observations: [],
          },
        ],
      },
    ],
    corrections: [],
  };
}

describe("Practical Assessment Checklist & Start UI (P12)", () => {
  it("renders score inputs per type, shows Saved autosave status, and displays 409 server comparison", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { success: true, data: buildSampleChecklist(), error: null, traceId: "t-chk" },
    });

    const putMock = vi.spyOn(apiClient, "put");
    putMock
      .mockResolvedValueOnce({
        data: {
          success: true,
          data: {
            id: 502,
            assignment_id: 21,
            criterion_id: 102,
            task_id: 10,
            score: null,
            outcome: "MEETS_STANDARD",
            observation: null,
            is_borderline: false,
            needs_more_evidence: false,
            entered_by: 2,
            version: 1,
            client_id: null,
            device_id: null,
            created_at: "2026-12-05T10:06:00Z",
            updated_at: "2026-12-05T10:06:00Z",
          },
          error: null,
          traceId: "t-put-1",
        },
      })
      .mockRejectedValueOnce(
        new AxiosError("Conflict", "ERR_BAD_REQUEST", undefined, undefined, {
          status: 409,
          statusText: "Conflict",
          headers: new AxiosHeaders(),
          config: { headers: new AxiosHeaders() },
          data: {
            success: false,
            data: null,
            error: {
              code: "CONFLICT",
              message: "Score updated concurrently",
              details: {
                server_result: {
                  id: 501,
                  assignment_id: 21,
                  criterion_id: 101,
                  task_id: 10,
                  score: 5,
                  outcome: null,
                  observation: null,
                  is_borderline: false,
                  needs_more_evidence: false,
                  entered_by: 2,
                  version: 4,
                  client_id: null,
                  device_id: null,
                  created_at: "2026-12-05T10:06:00Z",
                  updated_at: "2026-12-05T10:06:00Z",
                },
              },
            },
            traceId: "t-409",
          },
        }),
      );

    const user = userEvent.setup();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/assessor/candidates/21/checklist"]}>
          <Routes>
            <Route
              path="/assessor/candidates/:assignmentId/checklist"
              element={<AssessorChecklistPage />}
            />
          </Routes>
          <ToastContainer />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const progressMatches = await screen.findAllByText(/1 of 3 entered/i);
    expect(progressMatches.length).toBeGreaterThanOrEqual(1);
    // Neutral progress only; never display competent/percentage badges
    expect(screen.queryByText(/competent/i)).not.toBeInTheDocument();

    // CATEGORICAL & PASS_FAIL controls rendered
    expect(screen.getByRole("button", { name: "MEETS_STANDARD" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "PASS" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "FAIL" })).toBeInTheDocument();

    // Clicking CATEGORICAL option triggers debounced autosave -> shows "Saved"
    await user.click(screen.getByRole("button", { name: "MEETS_STANDARD" }));
    await waitFor(() => expect(screen.getByText("Saved")).toBeInTheDocument(), { timeout: 2500 });

    // Clicking NUMERIC rubric level hits mocked 409 -> displays side-by-side comparison & Reload
    await user.click(screen.getByRole("button", { name: "Standard (3)" }));
    expect(await screen.findByText(/concurrent edit conflict \(409\)/i, {}, { timeout: 2500 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /reload server value/i })).toBeInTheDocument();

    vi.restoreAllMocks();
  });

  it("blocks submit dialog when criteria are missing and warns (without blocking) for needs_more_evidence", async () => {
    const user = userEvent.setup();

    // 1. Missing mandatory criteria blocks Confirm & Lock Assessment
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.includes("/checklist")) {
        return {
          data: { success: true, data: buildSampleChecklist({ scoreAll: false }), error: null, traceId: "t1" },
        };
      }
      return { data: { success: true, data: { items: [], total: 0, page: 1, page_size: 50 }, error: null, traceId: "tc1" } };
    });
    const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view1 = render(
      <QueryClientProvider client={qc1}>
        <MemoryRouter initialEntries={["/assessor/candidates/21/checklist"]}>
          <Routes>
            <Route
              path="/assessor/candidates/:assignmentId/checklist"
              element={<AssessorChecklistPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await user.click(await screen.findByRole("button", { name: /review & submit/i }));
    expect(screen.getByText(/missing or unreasoned criteria/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /confirm & lock assessment/i })).toBeDisabled();
    view1.unmount();

    // 2. Complete criteria + needs_more_evidence shows warning but keeps submit enabled
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: {
        success: true,
        data: buildSampleChecklist({ scoreAll: true, needsEvidence: true }),
        error: null,
        traceId: "t2",
      },
    });
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc2}>
        <MemoryRouter initialEntries={["/assessor/candidates/21/checklist"]}>
          <Routes>
            <Route
              path="/assessor/candidates/:assignmentId/checklist"
              element={<AssessorChecklistPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await user.click(await screen.findByRole("button", { name: /review & submit/i }));
    expect(screen.getByText(/flagged as needing more evidence/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /confirm & lock assessment/i })).not.toBeDisabled();

    vi.restoreAllMocks();
  });

  it("shows Do not record ID numbers warning and blocks numeric sequences in Start Assessment", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: {
        success: true,
        data: {
          assignment: {
            id: 21,
            worker_id: 3,
            qualification_id: 1,
            qualification_version_id: 1,
            qualification_code: "QP-ILLUSTRATIVE-001",
            qualification_title: "Tailoring",
            qualification_version: "1.0",
            is_illustrative: true,
            warning: null,
            mode: "OFFLINE",
            scheduled_at: "2026-12-05T10:00:00Z",
            duration_minutes: 60,
            venue: null,
            instructions: null,
            status: "SCHEDULED",
            version: 1,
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
          skills: [],
          qualification_choice: null,
          latest_match_summary: null,
          previous_assessments: [],
          documents: [],
        },
        error: null,
        traceId: "t-det",
      },
    });
    const postSpy = vi.spyOn(apiClient, "post");

    const user = userEvent.setup();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/assessor/candidates/21/start"]}>
          <Routes>
            <Route
              path="/assessor/candidates/:assignmentId/start"
              element={<AssessorStartAssessmentPage />}
            />
          </Routes>
          <ToastContainer />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(
      await screen.findByText(/do not record id numbers or numeric document identifiers/i),
    ).toBeInTheDocument();
    await user.type(screen.getByPlaceholderText(/visual identity/i), "ID 1234 5678 9012");
    await user.click(screen.getByRole("button", { name: /confirm identity & start assessment/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/do not record id numbers/i);
    expect(postSpy).not.toHaveBeenCalled();

    vi.restoreAllMocks();
  });
});
