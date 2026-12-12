import "fake-indexeddb/auto";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectivityBanner } from "../components/ConnectivityBanner";
import { ToastContainer } from "../components/ToastContainer";
import { AssessorChecklistPage } from "../features/assessor/AssessorChecklistPage";
import { AssessorStartAssessmentPage } from "../features/assessor/AssessorStartAssessmentPage";
import {
  OBSERVATION_MAX_LENGTH,
  ValidatableCriterion,
  validateCriterionScore,
  validateIdentityNote,
  validateObservationText,
} from "../features/assessments/sharedValidation";
import { useAuthStore } from "../features/auth/store";
import {
  getEvidenceDb,
  putQueueItem,
  resetEvidenceDbForTests,
} from "../features/evidence/db";
import {
  EncryptedChunkIntegrityError,
  hashEncryptedMediaStreamed,
  migrateLegacyQueueItemsForUser,
  readDecryptedMediaSlice,
} from "../features/evidence/encryptedMediaStore";
import { LocalEvidenceQueueItem } from "../features/evidence/types";
import { EvidenceUploadManager } from "../features/evidence/uploadQueue";
import { OfflinePackagePayload } from "../features/offline/api";
import { getOfflineDb, resetOfflineDbForTests } from "../features/offline/offlineDb";
import { OfflinePackageScorer } from "../features/offline/OfflinePackageScorer";
import {
  loadOfflineResultsForAssignment,
  saveOfflineCriterionResult,
} from "../features/offline/offlineScoringService";
import { useOfflineVaultStore } from "../features/offline/useOfflineVaultStore";
import { saveOfflinePackage, setupVaultAndUnlock, unlockVault } from "../features/offline/vaultService";
import "../i18n";
import { apiClient, API_BASE_URL } from "../services/apiClient";

function buildParityPackage(status: "IN_PROGRESS" | "SCHEDULED" = "IN_PROGRESS"): OfflinePackagePayload {
  const now = Date.now();
  return {
    package_version: "p21-v1",
    etag: '"parity-etag"',
    generated_at: new Date(now).toISOString(),
    expires_at: new Date(now + 7 * 86_400_000).toISOString(),
    ttl_days: 7,
    assignment: {
      id: 701,
      status,
      mode: "OFFLINE",
      scheduled_at: new Date(now).toISOString(),
      duration_minutes: 60,
      venue: "Bay 4",
      instructions: "Inspect stitching.",
      qualification_id: 1,
      qualification_code: "QP-TAILOR",
      qualification_title: "Tailoring Qualification",
      qualification_version_id: 10,
      qualification_version: "v2",
      worker_display_name: "Meena Kumari",
      worker_trade: "Tailoring",
    },
    tasks: [
      {
        id: 21,
        nos_id: 31,
        nos_code: "NOS-01",
        title: "Precision Stitching",
        sort_order: 1,
        criteria: [
          {
            id: 301,
            nos_id: 31,
            criterion_code: "NUM-RUBRIC",
            description: "Stitch tension (discrete rubric)",
            scoring_type: "NUMERIC",
            max_score: "5.00",
            required_level: "3.00",
            mandatory: true,
            safety_critical: false,
            allowed_outcomes: null,
            sort_order: 1,
            rubric: {
              id: 1,
              title: "Tension Rubric",
              notes: null,
              levels: [
                {
                  id: 11,
                  label: "Needs Practice",
                  description: "Loose loops",
                  score_value: "1.00",
                  outcome_value: null,
                  sort_order: 1,
                },
                {
                  id: 12,
                  label: "Mastery",
                  description: "Even tension",
                  score_value: "5.00",
                  outcome_value: null,
                  sort_order: 2,
                },
              ],
            },
          },
          {
            id: 302,
            nos_id: 31,
            criterion_code: "NUM-CONT",
            description: "Seam allowance (continuous)",
            scoring_type: "NUMERIC",
            max_score: "10.00",
            required_level: "7.00",
            mandatory: false,
            safety_critical: false,
            allowed_outcomes: null,
            sort_order: 2,
            rubric: null,
          },
          {
            id: 303,
            nos_id: 31,
            criterion_code: "CAT-01",
            description: "Machine setup",
            scoring_type: "CATEGORICAL",
            max_score: null,
            required_level: null,
            mandatory: false,
            safety_critical: true,
            allowed_outcomes: ["EXCELLENT", "COMPETENT", "NEEDS_WORK"],
            sort_order: 3,
            rubric: null,
          },
          {
            id: 304,
            nos_id: 31,
            criterion_code: "PF-01",
            description: "Needle guard check",
            scoring_type: "PASS_FAIL",
            max_score: null,
            required_level: null,
            mandatory: false,
            safety_critical: false,
            allowed_outcomes: null,
            sort_order: 4,
            rubric: null,
          },
        ],
      },
    ],
    existing_results: [],
    existing_observations: [],
  };
}

describe("P21 Part B: Shared validation parity, offline scoring, chunked encryption, migration, connectivity", () => {
  beforeEach(async () => {
    await resetOfflineDbForTests(`sb_off_b_${Math.random().toString(36).slice(2)}`);
    await resetEvidenceDbForTests(`sb_ev_b_${Math.random().toString(36).slice(2)}`);
    useOfflineVaultStore.getState().resetInMemory();
    useAuthStore.getState().setSession({
      accessToken: "mem-tok",
      refreshToken: "mem-ref",
      user: {
        id: 55,
        name: "Assessor Priya",
        mobile: "9000000055",
        email: "priya@skillbridge.local",
        role: "ASSESSOR",
        status: "ACTIVE",
        language: "en",
      },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    useOfflineVaultStore.getState().resetInMemory();
    useAuthStore.getState().clearSession();
  });

  it("enforces identical validation between online AssessorChecklistPage and offline OfflinePackageScorer across all scoring types, NOT_ASSESSED, and observation caps", async () => {
    const pkg = buildParityPackage("IN_PROGRESS");
    await setupVaultAndUnlock(55, "ParityPass!2026", { targetPbkdf2Ms: 5 });
    await saveOfflinePackage(55, pkg);

    const onlinePutSpy = vi.spyOn(apiClient, "put").mockResolvedValue({ data: { success: true } });
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.includes("/checklist")) {
        return {
          data: {
            success: true,
            data: {
              assignment_id: pkg.assignment.id,
              worker_id: 12,
              worker_name: pkg.assignment.worker_display_name,
              status: "IN_PROGRESS",
              qualification_id: 1,
              qualification_code: pkg.assignment.qualification_code,
              qualification_title: pkg.assignment.qualification_title,
              qualification_version: pkg.assignment.qualification_version,
              tasks: pkg.tasks.map((tk) => ({
                ...tk,
                observations: [],
                criteria: tk.criteria.map((c) => ({
                  ...c,
                  guidance_notes: null,
                  rubric: c.rubric ? { ...c.rubric, levels: c.rubric.levels } : null,
                  result: null,
                  observations: [],
                })),
              })),
              observations: [],
              version: 1,
              progress: {
                total_criteria: 4,
                entered_criteria: 0,
                mandatory_total: 1,
                mandatory_entered: 0,
                safety_critical_total: 1,
                safety_critical_entered: 0,
                borderline_count: 0,
                needs_more_evidence_count: 0,
                needs_more_evidence_criteria: [],
                unverified_scored_criteria_count: 0,
                unverified_scored_criteria: [],
              },
            },
          },
        };
      }
      if (url.includes("/completeness")) {
        return {
          data: {
            success: true,
            data: {
              assignment_id: 701,
              qualification_version_id: 10,
              media_consent_granted: true,
              gps_consent_granted: false,
              criteria_with_evidence: 0,
              total_criteria: 4,
              completeness_ratio: 0,
              criteria: [],
            },
          },
        };
      }
      return { data: { success: true, data: [] } };
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const onlineRender = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/assessor/candidates/701/checklist"]}>
          <Routes>
            <Route path="/assessor/candidates/:assignmentId/checklist" element={<AssessorChecklistPage />} />
          </Routes>
          <ToastContainer />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText(/NUM-CONT/i)).toBeInTheDocument();

    // Case 1: Continuous numeric out-of-range (> max_score 10)
    const onlineContInput = onlineRender.container.querySelector(
      "input[type='number']",
    ) as HTMLInputElement;
    expect(onlineContInput).toBeTruthy();
    const onlineContCard = onlineContInput.closest("article")!;
    const onlineSaveBtn = onlineContCard.querySelector(
      "button[type='button']:nth-of-type(1)",
    ) as HTMLButtonElement | null;
    const onlineCardSave =
      Array.from(onlineContCard.querySelectorAll("button")).find((b) =>
        /save/i.test(b.textContent ?? ""),
      ) ?? onlineSaveBtn!;

    fireEvent.change(onlineContInput, { target: { value: "12" } });
    fireEvent.click(onlineCardSave);
    await waitFor(() => {
      expect(onlineRender.container.textContent).toMatch(/out of allowed range \[0, 10\]/i);
    });
    expect(onlinePutSpy).not.toHaveBeenCalled();

    // Case 2: Observation cap > 1000 chars on online checklist
    const onlineObs = onlineContCard.querySelector("input[type='text']") as HTMLInputElement;
    fireEvent.change(onlineContInput, { target: { value: "8" } });
    fireEvent.change(onlineObs, { target: { value: "x".repeat(OBSERVATION_MAX_LENGTH + 5) } });
    fireEvent.click(onlineCardSave);
    await waitFor(() => {
      expect(onlineRender.container.textContent).toMatch(/must not exceed 1000 characters/i);
    });

    onlineRender.unmount();

    // Now render OfflinePackageScorer with the SAME criteria
    const offlineRender = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <OfflinePackageScorer
            ownerUserId={55}
            pkg={pkg}
            onClose={() => undefined}
          />
          <ToastContainer />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await screen.findByTestId("offline-criterion-302");

    // Verify NOT_ASSESSED is disabled on mandatory & safety-critical offline too
    const mandatoryCard = screen.getByTestId("offline-criterion-301");
    expect(mandatoryCard.querySelector("input[type='checkbox']") as HTMLInputElement).toBeDisabled();
    const safetyCard = screen.getByTestId("offline-criterion-303");
    expect(safetyCard.querySelector("input[type='checkbox']") as HTMLInputElement).toBeDisabled();

    // Same out-of-range numeric error on offline scorer
    const offlineContInput = screen.getByLabelText(/score for num-cont/i);
    fireEvent.change(offlineContInput, { target: { value: "12" } });
    fireEvent.click(screen.getByTestId("offline-save-302"));
    await waitFor(() => {
      expect(offlineRender.container.textContent).toMatch(/out of allowed range \[0, 10\]/i);
    });

    // Same >2 decimal places error
    fireEvent.change(offlineContInput, { target: { value: "7.125" } });
    fireEvent.click(screen.getByTestId("offline-save-302"));
    await waitFor(() => {
      expect(offlineRender.container.textContent).toMatch(/at most 2 decimal places/i);
    });

    // Same >1000 char observation cap
    const offlineObs = document.getElementById("offline-obs-302") as HTMLTextAreaElement;
    fireEvent.change(offlineContInput, { target: { value: "8" } });
    fireEvent.change(offlineObs, { target: { value: "x".repeat(OBSERVATION_MAX_LENGTH + 5) } });
    fireEvent.click(screen.getByTestId("offline-save-302"));
    await waitFor(() => {
      expect(offlineRender.container.textContent).toMatch(/must not exceed 1000 characters/i);
    });

    // Shared matrix assertion across ALL 3 scoring types & NOT_ASSESSED rules
    const criteria = pkg.tasks[0].criteria as ValidatableCriterion[];
    expect(validateCriterionScore(criteria[0], { score: "5.00" }).valid).toBe(true);
    expect(validateCriterionScore(criteria[0], { score: "4.00" })).toMatchObject({ valid: false });
    expect(validateCriterionScore(criteria[2], { outcome: "BAD_VAL" })).toMatchObject({ valid: false });
    expect(validateCriterionScore(criteria[2], { outcome: "COMPETENT" })).toMatchObject({
      valid: true,
      outcome: "COMPETENT",
    });
    expect(validateCriterionScore(criteria[3], { outcome: "INVALID" })).toMatchObject({ valid: false });
    expect(validateCriterionScore(criteria[3], { outcome: "PASS" })).toMatchObject({
      valid: true,
      outcome: "PASS",
    });
    expect(
      validateCriterionScore(criteria[0], {
        isNotAssessed: true,
        observation: "Power off",
      }),
    ).toMatchObject({ valid: false });
    expect(
      validateCriterionScore(criteria[2], {
        isNotAssessed: true,
        observation: "Safety risk",
      }),
    ).toMatchObject({ valid: false });
    expect(
      validateCriterionScore(criteria[3], {
        isNotAssessed: true,
        observation: "no",
      }),
    ).toMatchObject({ valid: false });
    expect(
      validateCriterionScore(criteria[3], {
        isNotAssessed: true,
        score: "1",
        observation: "Broken rig",
      }),
    ).toMatchObject({ valid: false });
    expect(
      validateCriterionScore(criteria[3], {
        isNotAssessed: true,
        observation: "Rig missing power",
      }),
    ).toMatchObject({ valid: true, score: null, outcome: "NOT_ASSESSED" });
    expect(validateObservationText("a".repeat(1001)).valid).toBe(false);
    expect(validateIdentityNote("ID 123456").valid).toBe(false);

    // Online AssessorStartAssessmentPage shares identity note validation
    offlineRender.unmount();
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: {
        success: true,
        data: {
          assignment: {
            id: 701,
            worker_id: 12,
            qualification_id: 1,
            qualification_version_id: 10,
            qualification_code: "QP-TAILOR",
            qualification_title: "Tailoring",
            qualification_version: "v2",
            is_illustrative: false,
            warning: null,
            mode: "ONLINE",
            scheduled_at: null,
            duration_minutes: 60,
            venue: "Hub A",
            instructions: null,
            status: "SCHEDULED",
            version: 1,
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
            tasks: [],
            history: [],
          },
          profile: {
            worker_id: 12,
            worker_name: "Meena Kumari",
            trade: "Tailoring",
            years_experience: 5,
            location: "Salem",
            preferred_language: "en",
            profile_completion_percentage: 100,
          },
          media_consent_granted: true,
          experiences: [],
          skills: [],
          qualification_choice: null,
          latest_match_summary: null,
          previous_assessments: [],
          documents: [],
        },
      },
    });
    const postSpy = vi.spyOn(apiClient, "post");
    const startView = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/assessor/candidates/701/start"]}>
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

    await screen.findByText(/meena kumari/i);
    const idNoteInput = startView.container.querySelector("textarea") as HTMLTextAreaElement;
    const submitStartBtn = startView.container.querySelector("button[type='submit']") as HTMLButtonElement;
    fireEvent.change(idNoteInput, { target: { value: "Aadhaar 123456789012" } });
    fireEvent.click(submitStartBtn);
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /do not record id numbers or long numeric identifiers/i,
      );
    });
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("persists encrypted offline results with server-compatible fields, blocks Start & Submit offline, and never exposes plaintext", async () => {
    await setupVaultAndUnlock(55, "ScoringPass!99", { targetPbkdf2Ms: 5 });

    const scheduledPkg = buildParityPackage("SCHEDULED");
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const schedView = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <OfflinePackageScorer ownerUserId={55} pkg={scheduledPkg} onClose={() => undefined} />
          <ToastContainer />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByTestId("offline-start-blocked-banner")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /start assessment \(blocked offline\)/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /submit assessment \(online only\)/i })).toBeDisabled();
    schedView.unmount();

    const inProgPkg = buildParityPackage("IN_PROGRESS");
    await saveOfflinePackage(55, inProgPkg);

    const crit = inProgPkg.tasks[0].criteria[1] as ValidatableCriterion;
    const saved = await saveOfflineCriterionResult({
      userId: 55,
      assignmentId: 701,
      taskId: 21,
      criterion: crit,
      draft: { score: "8.5", observation: "Clean uniform seam" },
      isBorderline: true,
      needsMoreEvidence: true,
    });
    expect(saved.ok).toBe(true);
    if (!saved.ok) throw new Error("Expected ok");

    expect(saved.entry).toMatchObject({
      criterion_id: 302,
      task_id: 21,
      score: 8.5,
      outcome: null,
      observation: "Clean uniform seam",
      is_borderline: true,
      needs_more_evidence: true,
      base_version: null,
      local_version: 1,
      sync_state: "PENDING",
    });
    expect(saved.entry.client_id.length).toBeGreaterThan(10);
    expect(saved.entry.device_id.length).toBeGreaterThan(3);

    const rawRows = await getOfflineDb().offlineResults.toArray();
    expect(rawRows).toHaveLength(1);
    expect(JSON.stringify(rawRows[0])).not.toContain("Clean uniform seam");

    const loaded = await loadOfflineResultsForAssignment(55, 701);
    expect(loaded[302].observation).toBe("Clean uniform seam");
  });

  it("encrypts and streams a 104 MB synthetic fixture in chunks with bounded heap memory", async () => {
    await setupVaultAndUnlock(55, "StreamPass!2026", { targetPbkdf2Ms: 5 });

    const CHUNK_BYTES = 4 * 1024 * 1024; // 4 MB chunks -> 26 chunks = 104 MB
    const CHUNK_COUNT = 26;
    const TOTAL_BYTES = CHUNK_BYTES * CHUNK_COUNT;
    const baseChunk = new Uint8Array(CHUNK_BYTES);
    for (let i = 0; i < baseChunk.length; i += 4096) {
      baseChunk[i] = (i >> 12) & 0xff;
    }

    // Synthetic streamed Blob whose `.slice()` synthesizes ONE 4 MB slice at a time
    // without ever allocating all 104 MB in RAM at once.
    const streamedBlob = {
      size: TOTAL_BYTES,
      type: "video/webm",
      slice(start = 0, end = TOTAL_BYTES, contentType = ""): Blob {
        const len = Math.max(0, Math.min(TOTAL_BYTES, end) - Math.max(0, start));
        const view = new Uint8Array(len);
        const chunkIdx = Math.floor(start / CHUNK_BYTES);
        view.set(baseChunk.subarray(0, len));
        if (view.length > 0) view[0] = chunkIdx & 0xff;
        return new Blob([view], { type: contentType });
      },
      async arrayBuffer(): Promise<ArrayBuffer> {
        throw new Error("Full 104 MB arrayBuffer() must never be called!");
      },
    } as unknown as Blob;

    const uploadedParts: Array<{ partNumber: number; byteLength: number }> = [];
    let capturedInitSha = "";
    const manager = new EvidenceUploadManager({
      db: getEvidenceDb(),
      chunkEncryptSizeBytes: CHUNK_BYTES,
      getCompleteness: async () => ({
        assignment_id: 701,
        qualification_version_id: 10,
        media_consent_granted: true,
        gps_consent_granted: false,
        criteria_with_evidence: 0,
        total_criteria: 4,
        completeness_ratio: 0,
        criteria: [],
      }),
      initUpload: async (payload) => {
        capturedInitSha = payload.sha256;
        return {
          session: {
            session_id: "sess-104mb",
            evidence_id: 9901,
            status: "ACTIVE",
            chunk_size: CHUNK_BYTES,
            total_parts: CHUNK_COUNT,
            received_parts: [],
            missing_parts: Array.from({ length: CHUNK_COUNT }, (_, i) => i + 1),
            expires_at: new Date(Date.now() + 3600_000).toISOString(),
          },
          evidence: {
            id: 9901,
            assignment_id: 701,
            worker_id: 12,
            task_id: 21,
            criterion_id: 301,
            type: "VIDEO",
            original_filename: "large-stream.webm",
            sha256: capturedInitSha,
            size_bytes: TOTAL_BYTES,
            duration_sec: 120,
            mime: "video/webm",
            captured_at: new Date().toISOString(),
            captured_by: 55,
            device_id: "dev-stream",
            geo: null,
            status: "UPLOADING",
            version: 1,
            supersedes_id: null,
            failure_reason: null,
            probe: null,
            quality_flags: null,
            processing_log: null,
            processing_attempts: 0,
            processing_error: null,
            processed_at: null,
            scan_status: null,
            has_playback: false,
            thumbnail_count: 0,
            is_superseded: false,
            created_at: new Date().toISOString(),
          },
          geo_ignored_no_gps_consent: false,
          warnings: [],
        };
      },
      uploadPart: async ({ partNumber, blobSlice }) => {
        uploadedParts.push({ partNumber, byteLength: blobSlice.size });
        return {
          session_id: "sess-104mb",
          part_number: partNumber,
          size_bytes: blobSlice.size,
          sha256: "0".repeat(64),
          received_parts: uploadedParts.map((p) => p.partNumber),
          missing_parts: [],
        };
      },
      completeUpload: async () => ({
        session: {
          session_id: "sess-104mb",
          evidence_id: 9901,
          status: "COMPLETED",
          chunk_size: CHUNK_BYTES,
          total_parts: CHUNK_COUNT,
          received_parts: Array.from({ length: CHUNK_COUNT }, (_, i) => i + 1),
          missing_parts: [],
          expires_at: new Date(Date.now() + 3600_000).toISOString(),
        },
        evidence: {
          id: 9901,
          assignment_id: 701,
          worker_id: 12,
          task_id: 21,
          criterion_id: 301,
          type: "VIDEO",
          original_filename: "large-stream.webm",
          sha256: capturedInitSha,
          size_bytes: TOTAL_BYTES,
          duration_sec: 120,
          mime: "video/webm",
          captured_at: new Date().toISOString(),
          captured_by: 55,
          device_id: "dev-stream",
          geo: null,
          status: "PENDING_VERIFICATION",
          version: 1,
          supersedes_id: null,
          failure_reason: null,
          probe: null,
          quality_flags: null,
          processing_log: null,
          processing_attempts: 0,
          processing_error: null,
          processed_at: null,
          scan_status: null,
          has_playback: false,
          thumbnail_count: 0,
          is_superseded: false,
          created_at: new Date().toISOString(),
        },
      }),
      getEvidence: async () => ({
        id: 9901,
        assignment_id: 701,
        worker_id: 12,
        task_id: 21,
        criterion_id: 301,
        type: "VIDEO",
        original_filename: "large-stream.webm",
        sha256: capturedInitSha,
        size_bytes: TOTAL_BYTES,
        duration_sec: 120,
        mime: "video/webm",
        captured_at: new Date().toISOString(),
        captured_by: 55,
        device_id: "dev-stream",
        geo: null,
        status: "PENDING_VERIFICATION",
        version: 1,
        supersedes_id: null,
        failure_reason: null,
        probe: null,
        quality_flags: null,
        processing_log: null,
        processing_attempts: 0,
        processing_error: null,
        processed_at: null,
        scan_status: null,
        has_playback: false,
        thumbnail_count: 0,
        is_superseded: false,
        created_at: new Date().toISOString(),
      }),
    });
    manager.setActiveUser(55);

    const getHeapUsed = () =>
      (
        globalThis as unknown as {
          process?: { memoryUsage: () => { heapUsed: number } };
        }
      ).process?.memoryUsage().heapUsed ?? 0;

    const heapBefore = getHeapUsed();
    const item = await manager.enqueue({
      ownerUserId: 55,
      assignmentId: 701,
      taskId: 21,
      criterionId: 301,
      criterionCode: "CRIT-01",
      taskTitle: "Stitching",
      type: "VIDEO",
      filename: "large-stream.webm",
      mime: "video/webm",
      durationSec: 120,
      deviceId: "dev-stream",
      geo: null,
      replaceEvidenceId: null,
      blob: streamedBlob,
    });
    const heapAfterEncrypt = getHeapUsed();

    expect(item.encryptedAtRest).toBe(true);
    expect(item.blob).toBeNull();
    expect(item.encryptedTotalChunks).toBe(CHUNK_COUNT);

    const chunkRows = await getEvidenceDb().encryptedChunks.where("localId").equals(item.localId).toArray();
    expect(chunkRows).toHaveLength(CHUNK_COUNT);
    expect(new Set(chunkRows.map((c) => c.ivB64)).size).toBe(CHUNK_COUNT);

    // Wait for upload queue run & verify every part streamed cleanly and heap stayed well under 104 MB
    await waitFor(
      async () => {
        const cur = await getEvidenceDb().queue.get(item.localId);
        expect(cur?.status).toBe("PENDING_VERIFICATION");
      },
      { timeout: 15_000 },
    );
    const heapAfterUpload = getHeapUsed();
    expect(uploadedParts).toHaveLength(CHUNK_COUNT);
    // Peak heap delta stays cleanly below 75 MB for a 104 MB file
    expect(Math.max(heapAfterEncrypt, heapAfterUpload) - heapBefore).toBeLessThan(75 * 1024 * 1024);
  });

  it("detects swapped, dropped, and truncated encrypted chunks cleanly and aborts upload without sending corrupted data", async () => {
    await setupVaultAndUnlock(55, "TamperPass!2026", { targetPbkdf2Ms: 5 });
    const dek = useOfflineVaultStore.getState().dek!;
    const evDb = getEvidenceDb();

    const makeMgr = (uploadPartSpy: ReturnType<typeof vi.fn>) => {
      const mgr = new EvidenceUploadManager({
        db: evDb,
        chunkEncryptSizeBytes: 128 * 1024,
        getCompleteness: async () => ({
          assignment_id: 701,
          qualification_version_id: 10,
          media_consent_granted: true,
          gps_consent_granted: false,
          criteria_with_evidence: 0,
          total_criteria: 4,
          completeness_ratio: 0,
          criteria: [],
        }),
        initUpload: async () => {
          throw new Error("initUpload must not be reached when encrypted chunk integrity fails");
        },
        uploadPart: uploadPartSpy,
      });
      mgr.setActiveUser(55);
      return mgr;
    };

    // Helper: create encrypted item directly without auto-uploading first
    const createEncryptedItem = async (id: string) => {
      const data = new Uint8Array(300 * 1024).fill(42);
      const { storeEncryptedBlobChunks } = await import("../features/evidence/encryptedMediaStore");
      const meta = await storeEncryptedBlobChunks(dek, id, 55, new Blob([data], { type: "video/webm" }), evDb, {
        chunkSizeBytes: 128 * 1024,
      });
      const row: LocalEvidenceQueueItem = {
        localId: id,
        ownerUserId: 55,
        assignmentId: 701,
        taskId: 21,
        criterionId: 301,
        criterionCode: "CRIT-01",
        taskTitle: "Stitching",
        type: "VIDEO",
        filename: `${id}.webm`,
        mime: "video/webm",
        sizeBytes: data.byteLength,
        durationSec: 5,
        deviceId: "dev-tamper",
        capturedAt: new Date().toISOString(),
        geo: null,
        replaceEvidenceId: null,
        sha256: null,
        hashProgress: 0,
        sessionId: null,
        evidenceId: null,
        serverChunkSize: 128 * 1024,
        totalParts: 3,
        partsDone: [],
        status: "QUEUED",
        serverStatus: null,
        paused: false,
        attemptCount: 0,
        nextRetryAt: null,
        lastError: null,
        failureReason: null,
        createdAt: Date.now(),
        updatedAt: Date.now(),
        blob: null,
        encryptedAtRest: true,
        encryptedChunkSize: meta.chunkSizeBytes,
        encryptedTotalChunks: meta.totalChunks,
      };
      await putQueueItem(row, evDb);
      return row;
    };

    // 1. Swap chunk 0 & chunk 1 ciphertext/IV (AAD chunkIndex mismatch must fail)
    const swapItem = await createEncryptedItem("tamper-swap");
    const swapChunks = await evDb.encryptedChunks.where("localId").equals("tamper-swap").toArray();
    const c0 = swapChunks.find((c) => c.chunkIndex === 0)!;
    const c1 = swapChunks.find((c) => c.chunkIndex === 1)!;
    await evDb.encryptedChunks.update(c0.id, { ciphertext: c1.ciphertext, ivB64: c1.ivB64 });
    await evDb.encryptedChunks.update(c1.id, { ciphertext: c0.ciphertext, ivB64: c0.ivB64 });

    const swapUploadSpy = vi.fn();
    await expect(hashEncryptedMediaStreamed(dek, swapItem, evDb)).rejects.toBeInstanceOf(
      EncryptedChunkIntegrityError,
    );
    await makeMgr(swapUploadSpy).resumeEligibleForUser(55);
    await waitFor(async () => {
      const afterSwap = await evDb.queue.get("tamper-swap");
      expect(afterSwap?.status).toBe("UPLOAD_FAILED");
      expect(afterSwap?.failureReason).toBe("ENCRYPTED_CHUNK_TAMPERED");
    });
    expect(swapUploadSpy).not.toHaveBeenCalled();

    // 2. Drop chunk 1
    const dropItem = await createEncryptedItem("tamper-drop");
    await evDb.encryptedChunks.delete(`${dropItem.localId}:1`);
    await expect(readDecryptedMediaSlice(dek, dropItem, 0, dropItem.sizeBytes, evDb)).rejects.toBeInstanceOf(
      EncryptedChunkIntegrityError,
    );

    // 3. Truncate chunk 0 ciphertext
    const truncItem = await createEncryptedItem("tamper-trunc");
    const tc0 = (await evDb.encryptedChunks.get(`${truncItem.localId}:0`))!;
    await evDb.encryptedChunks.update(tc0.id, {
      ciphertext: tc0.ciphertext.slice(0, tc0.ciphertext.byteLength - 8),
    });
    await expect(hashEncryptedMediaStreamed(dek, truncItem, evDb)).rejects.toBeInstanceOf(
      EncryptedChunkIntegrityError,
    );
  });

  it("migrates legacy unencrypted queue rows cleanly on vault unlock without losing data", async () => {
    const legacyBytes = new Uint8Array(64 * 1024).fill(77);
    const evDb = getEvidenceDb();
    await setupVaultAndUnlock(55, "MigratePass!2026", {
      db: getOfflineDb(),
      evidenceDb: evDb,
      targetPbkdf2Ms: 5,
    });
    useOfflineVaultStore.getState().setVaultState({ status: "LOCKED", dek: null });

    const legacyItem: LocalEvidenceQueueItem = {
      localId: "legacy-row-1",
      ownerUserId: 55,
      assignmentId: 701,
      taskId: 21,
      criterionId: 301,
      criterionCode: "CRIT-01",
      taskTitle: "Stitching",
      type: "PHOTO",
      filename: "legacy.jpg",
      mime: "image/jpeg",
      sizeBytes: legacyBytes.byteLength,
      durationSec: null,
      deviceId: "dev-legacy",
      capturedAt: new Date().toISOString(),
      geo: null,
      replaceEvidenceId: null,
      sha256: null,
      hashProgress: 0,
      sessionId: null,
      evidenceId: null,
      serverChunkSize: 64 * 1024,
      totalParts: 1,
      partsDone: [],
      status: "QUEUED",
      serverStatus: null,
      paused: false,
      attemptCount: 0,
      nextRetryAt: null,
      lastError: null,
      failureReason: null,
      createdAt: Date.now(),
      updatedAt: Date.now(),
      blob: new Blob([legacyBytes], { type: "image/jpeg" }),
      encryptedAtRest: false,
    };
    await putQueueItem(legacyItem, evDb);

    await unlockVault(55, "MigratePass!2026", {
      db: getOfflineDb(),
      evidenceDb: evDb,
    });

    const migrated = await evDb.queue.get("legacy-row-1");
    expect(migrated?.blob).toBeNull();
    expect(migrated?.encryptedAtRest).toBe(true);
    expect(migrated?.encryptedTotalChunks).toBe(1);

    const dek = useOfflineVaultStore.getState().dek!;
    const slice = await readDecryptedMediaSlice(dek, migrated!, 0, legacyBytes.byteLength, evDb);
    const sliceBytes = await new Promise<Uint8Array>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
      reader.onerror = () => reject(reader.error ?? new Error("read failed"));
      reader.readAsArrayBuffer(slice);
    });
    expect(sliceBytes).toEqual(legacyBytes);

    // Extra idempotent call returns 0
    expect(await migrateLegacyQueueItemsForUser(55, dek, evDb)).toBe(0);
  });

  it("polls only public /health in ConnectivityBanner, backs off on error, pauses when hidden, and renders offline status", async () => {
    await setupVaultAndUnlock(55, "BannerPass!2026", { targetPbkdf2Ms: 5 });
    const pkg = buildParityPackage("IN_PROGRESS");
    await saveOfflinePackage(55, pkg);
    await saveOfflineCriterionResult({
      userId: 55,
      assignmentId: 701,
      taskId: 21,
      criterion: pkg.tasks[0].criteria[1] as ValidatableCriterion,
      draft: { score: "8" },
      isBorderline: false,
      needsMoreEvidence: false,
    });

    let visState: DocumentVisibilityState = "visible";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visState,
    });

    const fetchCalls: Array<{ url: string; init?: RequestInit }> = [];
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input, init) => {
        fetchCalls.push({ url: String(input), init });
        return new Response("down", { status: 503 });
      });

    vi.useFakeTimers();
    const bannerView = render(
      <MemoryRouter>
        <ConnectivityBanner initialProbeDelayMs={0} />
      </MemoryRouter>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(fetchCalls[0].url).toBe(`${API_BASE_URL.replace(/\/$/, "")}/health`);
    expect(fetchCalls[0].init?.headers).toBeUndefined();
    expect(screen.getByText(/server unreachable/i)).toBeInTheDocument();

    expect(screen.getByTestId("banner-pending-count")).toHaveTextContent(/1 pending offline/i);
    expect(screen.getByRole("button", { name: /sync now/i })).toBeDisabled();

    // First failure schedules 5000ms backoff
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4900);
    });
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(fetchSpy).toHaveBeenCalledTimes(2);

    // Hide document -> must stop polling
    visState = "hidden";
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    bannerView.unmount();
  });
});
