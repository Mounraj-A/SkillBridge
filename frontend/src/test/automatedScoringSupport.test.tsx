import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AssessorChecklistPage } from "../features/assessor/AssessorChecklistPage";
import { apiClient } from "../services/apiClient";

function buildFlag(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    assignment_id: 21,
    criterion_id: 101,
    criterion_code: "PC-MEAS-01",
    flag_type: "MISSING_EVIDENCE",
    group: "WORKFLOW",
    severity: "HIGH",
    explanation: "PC-MEAS-01 has recorded assessment data but NO_EVIDENCE.",
    evidence_ids: [],
    confidence: null,
    input_fingerprint: "fp1",
    engine_version: "p17-rules-v1",
    status: "OPEN",
    resolution_reason: null,
    acted_by: null,
    acted_by_name: null,
    acted_at: null,
    created_at: "2026-12-07T04:00:00Z",
    updated_at: "2026-12-07T04:00:00Z",
    ...overrides,
  };
}

function buildMultiTaskChecklist(opts?: {
  status?: string;
  openHighFlags?: ReturnType<typeof buildFlag>[];
}) {
  return {
    assignment_id: 21,
    status: opts?.status ?? "IN_PROGRESS",
    version: 3,
    mode: "OFFLINE",
    scheduled_at: "2026-12-05T10:00:00Z",
    started_at: "2026-12-05T10:05:00Z",
    submitted_at: opts?.status === "SUBMITTED_BY_ASSESSOR" ? "2026-12-05T11:00:00Z" : null,
    worker_name: "Lakshmi Worker",
    qualification_id: 1,
    qualification_code: "QP-ILLUSTRATIVE-001",
    qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
    qualification_version_id: 1,
    qualification_version: "1.0",
    is_illustrative: true,
    identity_check: null,
    progress: {
      total_criteria: 2,
      entered_criteria: 2,
      mandatory_total: 1,
      mandatory_entered: 1,
      safety_critical_total: 0,
      safety_critical_entered: 0,
      needs_more_evidence_count: 0,
      needs_more_evidence_criteria: [],
      unverified_scored_criteria_count: 0,
      unverified_scored_criteria: [],
      open_high_flags_count: opts?.openHighFlags?.length ?? 0,
      open_high_flags: opts?.openHighFlags ?? [],
    },
    tasks: [
      {
        id: 10,
        nos_id: 1,
        nos_code: "NOS-01",
        title: "Measurement",
        sort_order: 1,
        task_observations: [],
        criteria: [
          {
            id: 101,
            criterion_code: "PC-MEAS-01",
            description: "Measure garment dimensions.",
            scoring_type: "NUMERIC",
            max_score: 5,
            required_level: 3,
            mandatory: true,
            safety_critical: false,
            allowed_outcomes: null,
            sort_order: 1,
            rubric: null,
            result: {
              id: 501,
              assignment_id: 21,
              criterion_id: 101,
              task_id: 10,
              score: 3,
              outcome: null,
              observation: "Okay",
              is_borderline: false,
              needs_more_evidence: false,
              entered_by: 2,
              version: 1,
              client_id: null,
              device_id: null,
              created_at: "2026-12-05T10:10:00Z",
              updated_at: "2026-12-05T10:10:00Z",
            },
            observations: [],
          },
        ],
      },
      {
        id: 20,
        nos_id: 2,
        nos_code: "NOS-02",
        title: "Stitching",
        sort_order: 2,
        task_observations: [],
        criteria: [
          {
            id: 202,
            criterion_code: "PC-STITCH-01",
            description: "Straight seam stitching.",
            scoring_type: "NUMERIC",
            max_score: 5,
            required_level: 3,
            mandatory: false,
            safety_critical: false,
            allowed_outcomes: null,
            sort_order: 1,
            rubric: null,
            result: {
              id: 502,
              assignment_id: 21,
              criterion_id: 202,
              task_id: 20,
              score: 1,
              outcome: null,
              observation: "Clean stitch",
              is_borderline: false,
              needs_more_evidence: false,
              entered_by: 2,
              version: 1,
              client_id: null,
              device_id: null,
              created_at: "2026-12-05T10:15:00Z",
              updated_at: "2026-12-05T10:15:00Z",
            },
            observations: [],
          },
        ],
      },
    ],
    corrections: [],
  };
}

function renderChecklist() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/assessor/candidates/21/checklist"]}>
        <ToastContainer />
        <Routes>
          <Route
            path="/assessor/candidates/:assignmentId/checklist"
            element={<AssessorChecklistPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("P17 Automated Review advisory panel & submit warning", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it(
    "groups workflow vs automated flags, validates dismiss reason, jumps to criterion, and shows HIGH warning on submit",
    async () => {
      const user = userEvent.setup();
      const wfFlag = buildFlag({ id: 10, criterion_id: 101, criterion_code: "PC-MEAS-01" });
      const autoFlag = buildFlag({
        id: 11,
        criterion_id: 202,
        criterion_code: "PC-STITCH-01",
        flag_type: "LOW_SCORE",
        group: "AUTOMATED",
        severity: "MEDIUM",
        explanation: "PC-STITCH-01 score (1) is below the stated required level (3).",
      });

      vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
        if (url.includes("/checklist")) {
          return {
            data: {
              success: true,
              data: buildMultiTaskChecklist({ openHighFlags: [wfFlag] }),
              error: null,
              traceId: null,
            },
          } as never;
        }
        if (url.includes("/scoring-flags")) {
          return {
            data: {
              success: true,
              data: {
                assignment_id: 21,
                ai_consent_granted: true,
                automated_status: "COMPLETED",
                advisory_disclaimer:
                  "These are automated suggestions to help you review. You decide the result.",
                items: [wfFlag, autoFlag],
              },
              error: null,
              traceId: null,
            },
          } as never;
        }
        if (url.includes("/evidence-completeness")) {
          return {
            data: {
              success: true,
              data: {
                assignment_id: 21,
                qualification_version_id: 1,
                media_consent_granted: true,
                gps_consent_granted: false,
                criteria_with_evidence: 0,
                criteria_with_verified_evidence: 0,
                total_criteria: 2,
                completeness_ratio: 0,
                verified_completeness_ratio: 0,
                criteria: [],
              },
              error: null,
              traceId: null,
            },
          } as never;
        }
        throw new Error(`Unexpected GET ${url}`);
      });

      const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => {
        if (url.includes("/dismiss")) {
          return {
            data: {
              success: true,
              data: { ...autoFlag, status: "DISMISSED", resolution_reason: "Checked separately" },
              error: null,
              traceId: null,
            },
          } as never;
        }
        return { data: { success: true, data: {}, error: null, traceId: null } } as never;
      });

      renderChecklist();

      // Advisory disclaimer and grouped headings rendered cleanly
      expect(
        await screen.findByText(/automated suggestions to help you review/i),
      ).toBeInTheDocument();
      expect(await screen.findByText(/workflow checks \(1\)/i)).toBeInTheDocument();
      expect(await screen.findByText(/automated checks \(1\)/i)).toBeInTheDocument();
      expect(screen.queryByText(/ai says/i)).not.toBeInTheDocument();

      // Jump-to-criterion switches NOS tab from NOS-01 to NOS-02 and reveals PC-STITCH-01 card
      const scrollSpy = vi.fn();
      window.HTMLElement.prototype.scrollIntoView = scrollSpy;
      await user.click(screen.getByRole("button", { name: /pc-stitch-01/i }));
      expect(await screen.findByText(/straight seam stitching\./i)).toBeInTheDocument();

      // Dismiss requires >= 3 characters plain-text reason
      const dismissBtns = screen.getAllByRole("button", { name: /^dismiss$/i });
      await user.click(dismissBtns[1]);
      await user.click(screen.getByRole("button", { name: /confirm dismiss/i }));
      expect(await screen.findByRole("alert")).toHaveTextContent(/at least 3 characters/i);
      expect(postSpy).not.toHaveBeenCalled();

      await user.type(
        screen.getByPlaceholderText(/explain why this advisory flag is dismissed/i),
        "Checked separately",
      );
      await user.click(screen.getByRole("button", { name: /confirm dismiss/i }));
      await waitFor(() => {
        expect(postSpy).toHaveBeenCalledWith("/scoring-flags/11/dismiss", {
          reason: "Checked separately",
        });
      });

      // Open submit dialog -> displays OPEN HIGH flag warning without blocking confirm button
      await user.click(screen.getByRole("button", { name: /review & submit/i }));
      const dialog = await screen.findByRole("dialog");
      expect(dialog).toHaveTextContent(/1 open high advisory flags remain/i);
      expect(
        screen.getByRole("button", { name: /confirm & lock assessment/i }),
      ).not.toBeDisabled();
    },
    15_000,
  );

  it("shows workflow checks cleanly and consent-required notice when AI consent is missing", async () => {
    const wfFlag = buildFlag({ id: 10 });
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.includes("/checklist")) {
        return {
          data: {
            success: true,
            data: buildMultiTaskChecklist({ status: "SUBMITTED_BY_ASSESSOR" }),
            error: null,
            traceId: null,
          },
        } as never;
      }
      if (url.includes("/scoring-flags")) {
        return {
          data: {
            success: true,
            data: {
              assignment_id: 21,
              ai_consent_granted: false,
              automated_status: "CONSENT_REQUIRED",
              advisory_disclaimer:
                "These are automated suggestions to help you review. You decide the result.",
              items: [wfFlag],
            },
            error: null,
            traceId: null,
          },
        } as never;
      }
      if (url.includes("/evidence-completeness")) {
        return {
          data: {
            success: true,
            data: {
              assignment_id: 21,
              qualification_version_id: 1,
              media_consent_granted: true,
              gps_consent_granted: false,
              criteria_with_evidence: 0,
              criteria_with_verified_evidence: 0,
              total_criteria: 2,
              completeness_ratio: 0,
              verified_completeness_ratio: 0,
              criteria: [],
            },
            error: null,
            traceId: null,
          },
        } as never;
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    renderChecklist();

    expect(await screen.findByText(/workflow checks \(1\)/i)).toBeInTheDocument();
    expect(
      screen.getByText(/automated checks paused \(ai consent required\)/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/results are locked after submission; any changes must go through a correction request/i),
    ).toBeInTheDocument();
  });
});
