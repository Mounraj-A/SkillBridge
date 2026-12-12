import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AssessorChecklistPage } from "../features/assessor/AssessorChecklistPage";
import { EvidenceVerificationPlayerPage } from "../features/evidence/EvidenceVerificationPlayerPage";
import * as evidenceApi from "../features/evidence/api";
import {
  MAX_PLAYBACK_URL_RETRIES,
  useResilientPlaybackUrl,
} from "../features/evidence/useResilientPlaybackUrl";
import { apiClient } from "../services/apiClient";

function buildChecklistFixture(opts?: {
  usable?: number;
  verified?: number;
  unverifiedScoredCount?: number;
}) {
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
    identity_check: null,
    progress: {
      total_criteria: 1,
      entered_criteria: 1,
      mandatory_total: 1,
      mandatory_entered: 1,
      safety_critical_total: 0,
      safety_critical_entered: 0,
      needs_more_evidence_count: 0,
      needs_more_evidence_criteria: [],
      unverified_scored_criteria_count: opts?.unverifiedScoredCount ?? 0,
      unverified_scored_criteria:
        (opts?.unverifiedScoredCount ?? 0) > 0
          ? [
              {
                criterion_id: 101,
                criterion_code: "PC-MEAS-01",
                nos_code: "NOS-ILLUSTRATIVE-01",
                mandatory: true,
                safety_critical: false,
                description: "Measure body dimensions accurately.",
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
                  label: "Standard",
                  score_value: 3,
                  outcome_value: null,
                  description: "Within tolerance",
                  sort_order: 1,
                },
              ],
            },
            result: {
              id: 501,
              assignment_id: 21,
              criterion_id: 101,
              task_id: 10,
              score: 3,
              outcome: null,
              observation: "Good",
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
            usable_evidence_count: opts?.usable ?? 2,
            verified_evidence_count: opts?.verified ?? 1,
            pending_verification_count: 1,
            rejected_evidence_count: 0,
            additional_evidence_required_count: 0,
            has_usable_evidence: true,
            has_verified_evidence: (opts?.verified ?? 1) > 0,
          },
        ],
      },
    ],
    corrections: [],
  };
}

function buildHistoryFixture(status = "PENDING_VERIFICATION") {
  return {
    evidence: {
      id: 77,
      assignment_id: 21,
      worker_id: 9,
      task_id: 10,
      criterion_id: 101,
      type: "VIDEO" as const,
      original_filename: "stitch_clip.mp4",
      sha256: "a".repeat(64),
      size_bytes: 2_000_000,
      duration_sec: 30,
      mime: "video/mp4",
      captured_at: "2026-12-07T04:00:00Z",
      captured_by: 2,
      device_id: "cam-1",
      geo: null,
      status,
      version: 1,
      supersedes_id: null,
      failure_reason: null,
      probe: { duration_sec: 30, playback_fps: 25 },
      quality_flags: ["TOO_DARK"],
      processing_log: null,
      processing_attempts: 1,
      processing_error: null,
      processed_at: "2026-12-07T04:01:00Z",
      scan_status: "CLEAN",
      has_playback: true,
      thumbnail_count: 1,
      is_superseded: false,
      created_at: "2026-12-07T04:00:00Z",
    },
    possible_duplicate: false,
    verifications: [],
    segments: [],
    comments: [],
  };
}

function renderWithRouter(ui: React.ReactNode, initialPath: string, routePath: string) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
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

describe("P16 Evidence verification player, resilient URL retry & checklist warnings", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it(
    "validates required comments on REJECTED and uses neutral decision labels",
    async () => {
    const user = userEvent.setup();
    vi.spyOn(evidenceApi, "getEvidenceHistory").mockResolvedValue(buildHistoryFixture());
    vi.spyOn(evidenceApi, "getEvidenceStreamUrl").mockResolvedValue({
      evidence_id: 77,
      url: "https://minio.local/video.mp4",
      expires_in_seconds: 180,
      mime: "video/mp4",
      disposition: "inline",
    });
    const verifySpy = vi.spyOn(evidenceApi, "verifyEvidenceItem").mockResolvedValue({
      evidence: buildHistoryFixture("REJECTED").evidence,
      verification: {
        id: 1,
        evidence_id: 77,
        verifier_id: 2,
        verifier_name: "Meera",
        decision: "REJECTED",
        comment: "Out of focus",
        decided_after_submission: false,
        created_at: "2026-12-07T04:10:00Z",
      },
      replayed: false,
    });
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.includes("/checklist")) {
        return {
          data: { success: true, data: buildChecklistFixture(), error: null, trace_id: null },
        } as never;
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    renderWithRouter(
      <EvidenceVerificationPlayerPage />,
      "/assessor/candidates/21/verify/77",
      "/assessor/candidates/:assignmentId/verify/:evidenceId",
    );

    const rejectedRadio = await screen.findByRole("radio", { name: /^not accepted$/i });
    expect(
      screen.getByRole("radio", { name: /accepted as evidence for this criterion/i }),
    ).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /more evidence needed/i })).toBeInTheDocument();

    // Reject without comment shows error and does not call API
    await user.click(rejectedRadio);
    await user.click(screen.getByRole("button", { name: /record decision/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/plain-text explanation/i);
    expect(verifySpy).not.toHaveBeenCalled();

    // Enter comment -> opens confirmation prompt -> confirm -> calls verifyEvidenceItem
    await user.type(screen.getByPlaceholderText(/write a concise factual note/i), "Out of focus");
    await user.click(screen.getByRole("button", { name: /record decision/i }));
    const confirmBtn = await screen.findByRole("button", { name: /confirm not accepted/i });
    await user.click(confirmBtn);

    await waitFor(() => {
      expect(verifySpy).toHaveBeenCalledWith(77, {
        decision: "REJECTED",
        comment: "Out of focus",
      });
    });
  }, 15_000);

  it(
    "creates timestamped segment from player currentTime and disables keyboard shortcuts while typing",
    async () => {
    const user = userEvent.setup();
    vi.spyOn(evidenceApi, "getEvidenceHistory").mockResolvedValue(buildHistoryFixture());
    vi.spyOn(evidenceApi, "getEvidenceStreamUrl").mockResolvedValue({
      evidence_id: 77,
      url: "https://minio.local/video.mp4",
      expires_in_seconds: 180,
      mime: "video/mp4",
      disposition: "inline",
    });
    const segSpy = vi.spyOn(evidenceApi, "createEvidenceSegment").mockResolvedValue({
      id: 901,
      evidence_id: 77,
      criterion_id: 101,
      criterion_code: "PC-MEAS-01",
      criterion_description: "Measure body dimensions accurately.",
      is_primary_criterion: true,
      start_sec: 12,
      end_sec: 18,
      label: "Tape alignment",
      range_unverified: false,
      created_by: 2,
      created_by_name: "Meera",
      created_at: "2026-12-07T04:12:00Z",
      deleted_at: null,
      deleted_by: null,
    });
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { success: true, data: buildChecklistFixture(), error: null, trace_id: null },
    } as never);

    const { container } = renderWithRouter(
      <EvidenceVerificationPlayerPage />,
      "/assessor/candidates/21/verify/77",
      "/assessor/candidates/:assignmentId/verify/:evidenceId",
    );

    const labelInput = await screen.findByPlaceholderText(/safety guard positioning/i);
    const videoEl = container.querySelector("video") as HTMLVideoElement;
    expect(videoEl).not.toBeNull();
    Object.defineProperty(videoEl, "currentTime", { value: 12, writable: true });
    const pauseSpy = vi.spyOn(videoEl, "pause").mockImplementation(() => undefined);

    // Typing 'j' or Space inside input must NOT trigger player seek/pause side-effects
    await user.click(labelInput);
    await user.type(labelInput, "Tape j alignment");
    expect(labelInput).toHaveValue("Tape j alignment");
    expect(pauseSpy).not.toHaveBeenCalled();

    const startInput = screen.getByLabelText(/start \(sec\)/i) as HTMLInputElement;
    const endInput = screen.getByLabelText(/end \(sec\)/i) as HTMLInputElement;
    await user.clear(startInput);
    await user.type(startInput, "12");
    await user.clear(endInput);
    await user.type(endInput, "18");

    await user.click(screen.getByRole("button", { name: /add tag/i }));
    await waitFor(() => {
      expect(segSpy).toHaveBeenCalledWith(77, {
        criterion_id: 101,
        start_sec: 12,
        end_sec: 18,
        label: "Tape j alignment",
      });
    });
  }, 15_000);

  it("retries signed playback URL up to 3 times with backoff while preserving snapshot", async () => {
    vi.useFakeTimers();
    const urlSpy = vi.spyOn(evidenceApi, "getEvidenceStreamUrl").mockResolvedValue({
      evidence_id: 77,
      url: "https://minio.local/fresh.mp4",
      expires_in_seconds: 180,
      mime: "video/mp4",
      disposition: "inline",
    });

    const { result } = renderHook(() => useResilientPlaybackUrl(77, true, "playback"));

    await act(async () => {
      await Promise.resolve();
    });
    expect(urlSpy).toHaveBeenCalledTimes(1);

    for (let i = 1; i <= MAX_PLAYBACK_URL_RETRIES; i += 1) {
      act(() => {
        result.current.handlePlaybackError({ currentTime: 14.5, wasPlaying: true });
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });
    }
    expect(urlSpy).toHaveBeenCalledTimes(1 + MAX_PLAYBACK_URL_RETRIES);
    expect(result.current.resumeSnapshot).toEqual({ currentTime: 14.5, wasPlaying: true });

    // 4th error exceeds max retries and reports manual retry error
    act(() => {
      result.current.handlePlaybackError({ currentTime: 14.5, wasPlaying: true });
    });
    expect(result.current.error).toMatch(/after 3 attempts/i);

    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("displays verification evidence counts and unverified scored warning in submit dialog", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.includes("/checklist")) {
        return {
          data: {
            success: true,
            data: buildChecklistFixture({ usable: 2, verified: 1, unverifiedScoredCount: 1 }),
            error: null,
            trace_id: null,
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
              criteria_with_evidence: 1,
              criteria_with_verified_evidence: 1,
              total_criteria: 1,
              completeness_ratio: 1,
              verified_completeness_ratio: 1,
              criteria: [],
            },
            error: null,
            trace_id: null,
          },
        } as never;
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    renderWithRouter(
      <AssessorChecklistPage />,
      "/assessor/candidates/21/checklist",
      "/assessor/candidates/:assignmentId/checklist",
    );

    expect(
      await screen.findByText(/verify evidence \(2 usable · 1 verified\)/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /review & submit/i }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(/1 scored criteria still lack verified evidence/i);
    expect(
      screen.getByRole("button", { name: /confirm & lock assessment/i }),
    ).not.toBeDisabled();

    vi.restoreAllMocks();
  });
});
