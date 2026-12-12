import "fake-indexeddb/auto";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError, AxiosHeaders } from "axios";
import { sha256 } from "hash-wasm";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { useAuthStore } from "../features/auth/store";
import {
  normalizeDeclaredMime,
  validateClientEvidenceFile,
} from "../features/evidence/constants";
import {
  freeCompletedSpaceForUser,
  getEvidenceDb,
  putQueueItem,
  resetEvidenceDbForTests,
} from "../features/evidence/db";
import { EvidenceCapturePage } from "../features/evidence/EvidenceCapturePage";
import { computeLowStorageWarning } from "../features/evidence/quota";
import { hashBlobInSlices } from "../features/evidence/sha256Core";
import { EventSourceLike, EvidenceSseClient } from "../features/evidence/sseClient";
import { EvidenceCompletenessResponse, LocalEvidenceQueueItem } from "../features/evidence/types";
import {
  classifyHttpFailure,
  computeBackoffWithJitterMs,
  evidenceUploadManager,
  EvidenceUploadManager,
} from "../features/evidence/uploadQueue";
import { apiClient } from "../services/apiClient";

function makeQueueItem(overrides: Partial<LocalEvidenceQueueItem> = {}): LocalEvidenceQueueItem {
  const blob = overrides.blob ?? new Blob([new Uint8Array([0, 1, 2, 3])], { type: "video/mp4" });
  return {
    localId: "item-1",
    ownerUserId: 7,
    assignmentId: 42,
    taskId: 10,
    criterionId: 101,
    criterionCode: "PC-01",
    taskTitle: "Measure fabric",
    type: "VIDEO",
    filename: "clip.mp4",
    mime: "video/mp4",
    sizeBytes: blob.size,
    durationSec: 5,
    deviceId: "web-test-device",
    capturedAt: "2026-12-06T10:00:00.000Z",
    geo: null,
    replaceEvidenceId: null,
    blob,
    sha256: null,
    hashProgress: 0,
    sessionId: null,
    evidenceId: null,
    serverChunkSize: null,
    totalParts: null,
    partsDone: [],
    status: "QUEUED",
    serverStatus: null,
    paused: false,
    attemptCount: 0,
    nextRetryAt: null,
    lastError: null,
    failureReason: null,
    createdAt: 1000,
    updatedAt: 1000,
    ...overrides,
  };
}

function makeAxiosError(status: number, code: string, message: string): AxiosError {
  const headers = new AxiosHeaders();
  const err = new AxiosError(message, `ERR_${status}`, undefined, undefined, {
    status,
    statusText: "Err",
    headers,
    config: { headers },
    data: {
      success: false,
      data: null,
      error: { code, message, details: null },
      traceId: "tr-1",
    },
  });
  return err;
}

describe("P15 Evidence capture & upload queue", () => {
  beforeEach(async () => {
    await resetEvidenceDbForTests(`test-db-${Math.random().toString(36).slice(2)}`);
  });

  afterEach(async () => {
    evidenceUploadManager.setActiveUser(null);
    cleanup();
    await new Promise((resolve) => setTimeout(resolve, 20));
    vi.restoreAllMocks();
  });

  it("strips codec parameters cleanly without altering base MIME allowlist", () => {
    expect(normalizeDeclaredMime("VIDEO", "video/webm;codecs=vp9,opus")).toBe("video/webm");
    expect(normalizeDeclaredMime("VIDEO", "VIDEO/MP4;codecs=avc1,mp4a.40.2")).toBe("video/mp4");
    expect(normalizeDeclaredMime("AUDIO", "audio/webm;codecs=opus")).toBe("audio/webm");
    expect(normalizeDeclaredMime("AUDIO", "video/webm;codecs=opus")).toBe("audio/webm");
    expect(normalizeDeclaredMime("DOC", "application/x-msdownload")).toBeNull();

    const tooLarge = validateClientEvidenceFile("PHOTO", {
      name: "big.jpg",
      type: "image/jpeg",
      size: 20 * 1024 * 1024,
    });
    expect(tooLarge).toEqual({ ok: false, code: "TOO_LARGE", maxBytes: 15 * 1024 * 1024 });
  });

  it("computes SHA-256 incrementally over slices matching known vectors and multi-slice blobs", async () => {
    const emptyDigest = await hashBlobInSlices(new Blob([]));
    expect(emptyDigest).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");

    const abcDigest = await hashBlobInSlices(new Blob(["abc"]));
    expect(abcDigest).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");

    const nistTwoBlock = await hashBlobInSlices(
      new Blob(["abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"]),
    );
    expect(nistTwoBlock).toBe("248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");

    // 260 KB buffer split across multiple 64 KB slices
    const payload = new Uint8Array(260 * 1024);
    for (let i = 0; i < payload.length; i += 1) {
      payload[i] = (i * 31) & 0xff;
    }
    const expected = await sha256(payload);
    const progressMarks: number[] = [];
    const actual = await hashBlobInSlices(new Blob([payload]), {
      sliceBytes: 64 * 1024,
      onProgress: (p) => progressMarks.push(p),
    });

    expect(actual).toBe(expected);
    expect(progressMarks.length).toBeGreaterThanOrEqual(4);
    expect(progressMarks[progressMarks.length - 1]).toBe(100);
  });

  it("classifies HTTP status responses and computes jittered exponential backoff", () => {
    expect(classifyHttpFailure(401, "UNAUTHORIZED", "Expired").kind).toBe("AUTH_REQUIRED");
    expect(classifyHttpFailure(403, "FORBIDDEN", "No consent").kind).toBe("BLOCKED");
    expect(classifyHttpFailure(409, "CONFLICT", "Not in progress").kind).toBe("BLOCKED");
    expect(classifyHttpFailure(415, "UNSUPPORTED_MEDIA_TYPE", "Bad MIME").kind).toBe(
      "PERMANENT_FAILURE",
    );
    expect(classifyHttpFailure(422, "CHECKSUM_MISMATCH", "Mismatch").kind).toBe(
      "PERMANENT_FAILURE",
    );
    expect(classifyHttpFailure(429, "RATE_LIMITED", "Slow down", 4000)).toEqual({
      kind: "RATE_LIMIT",
      retryAfterMs: 4000,
      message: "Slow down",
    });
    expect(classifyHttpFailure(503, "SERVER_ERR", "Down").kind).toBe("RETRYABLE");

    expect(computeBackoffWithJitterMs(1, { baseMs: 1000, randomFn: () => 0 })).toBe(1000);
    expect(computeBackoffWithJitterMs(2, { baseMs: 1000, randomFn: () => 0.5 })).toBe(2300);
    expect(computeBackoffWithJitterMs(3, { baseMs: 1000, maxMs: 5000, randomFn: () => 1 })).toBe(
      5000,
    );
  });

  it("persists queue in IndexedDB without tokens, resumes after reload without duplicate init, and uploads only missing parts", async () => {
    const db = getEvidenceDb();
    const partBytes = new Uint8Array(8192).fill(7);
    const fullBlob = new Blob([partBytes], { type: "video/mp4" });
    const fullSha = await hashBlobInSlices(fullBlob);

    // Pre-existing queued session (part 1 done on server, part 2 missing) simulating pre-reload state
    const existing = makeQueueItem({
      localId: "resume-1",
      ownerUserId: 7,
      blob: fullBlob,
      sizeBytes: fullBlob.size,
      sha256: fullSha,
      sessionId: "11111111-1111-4111-8111-111111111111",
      evidenceId: 901,
      serverChunkSize: 4096,
      totalParts: 2,
      partsDone: [1],
      status: "UPLOADING",
    });
    await putQueueItem(existing, db);

    // Verify no auth token keys are stored inside IndexedDB row
    const stored = await db.queue.get("resume-1");
    expect(stored).toBeDefined();
    const serializedMeta = JSON.stringify({ ...stored, blob: undefined });
    expect(serializedMeta).not.toMatch(/token|password|authorization/i);

    const initSpy = vi.fn();
    const uploadedParts: number[] = [];
    const managerAfterReload = new EvidenceUploadManager({
      db,
      getCompleteness: vi.fn().mockResolvedValue({
        assignment_id: 42,
        qualification_version_id: 1,
        media_consent_granted: true,
        gps_consent_granted: false,
        criteria_with_evidence: 0,
        total_criteria: 3,
        completeness_ratio: 0,
        criteria: [],
      }),
      initUpload: initSpy,
      getSessionStatus: vi.fn().mockResolvedValue({
        session_id: "11111111-1111-4111-8111-111111111111",
        evidence_id: 901,
        status: "ACTIVE",
        chunk_size: 4096,
        total_parts: 2,
        received_parts: [1],
        missing_parts: [2],
        expires_at: "2026-12-07T10:00:00Z",
      }),
      uploadPart: vi.fn(async ({ partNumber }) => {
        uploadedParts.push(partNumber);
        return {
          session_id: "11111111-1111-4111-8111-111111111111",
          part_number: partNumber,
          size_bytes: 4096,
          sha256: "ab".repeat(32),
          received_parts: [1, 2],
          missing_parts: [],
        };
      }),
      completeUpload: vi.fn().mockResolvedValue({
        session: {
          session_id: "11111111-1111-4111-8111-111111111111",
          evidence_id: 901,
          status: "COMPLETED",
          chunk_size: 4096,
          total_parts: 2,
          received_parts: [1, 2],
          missing_parts: [],
          expires_at: "2026-12-07T10:00:00Z",
        },
        evidence: {
          id: 901,
          assignment_id: 42,
          worker_id: 1,
          task_id: 10,
          criterion_id: 101,
          type: "VIDEO",
          original_filename: "clip.mp4",
          sha256: fullSha,
          size_bytes: fullBlob.size,
          duration_sec: 5,
          mime: "video/mp4",
          captured_at: "2026-12-06T10:00:00Z",
          captured_by: 7,
          device_id: "web-test-device",
          geo: null,
          status: "UPLOADED",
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
          created_at: "2026-12-06T10:00:00Z",
        },
      }),
      hashPart: async () => "cd".repeat(32),
    });

    managerAfterReload.setActiveUser(7);
    await waitFor(async () => {
      const item = await db.queue.get("resume-1");
      expect(item?.lastError).toBeNull();
      expect(item?.status).toBe("PROCESSING");
    });
    managerAfterReload.setActiveUser(null);

    expect(initSpy).not.toHaveBeenCalled(); // Idempotent: never creates a second evidence row
    expect(uploadedParts).toEqual([2]); // Uploads ONLY missing part 2
  });

  it("blocks item when 403/409 or consent revoked while preserving blob, and pauses on 401", async () => {
    const db = getEvidenceDb();
    await putQueueItem(makeQueueItem({ localId: "consent-revoked", ownerUserId: 7 }), db);

    const revManager = new EvidenceUploadManager({
      db,
      getCompleteness: vi.fn().mockResolvedValue({
        assignment_id: 42,
        qualification_version_id: 1,
        media_consent_granted: false,
        gps_consent_granted: false,
        criteria_with_evidence: 0,
        total_criteria: 3,
        completeness_ratio: 0,
        criteria: [],
      }),
    });

    await revManager.processSingleItem("consent-revoked");
    const blockedRow = await db.queue.get("consent-revoked");
    expect(blockedRow?.status).toBe("BLOCKED");
    expect(blockedRow?.blob).not.toBeNull();

    // 401 pauses queue while keeping data intact
    await putQueueItem(
      makeQueueItem({ localId: "auth-err", ownerUserId: 7, sha256: "aa".repeat(32) }),
      db,
    );
    const authManager = new EvidenceUploadManager({
      db,
      getCompleteness: vi.fn().mockRejectedValue(makeAxiosError(401, "UNAUTHORIZED", "Expired")),
    });
    await authManager.processSingleItem("auth-err");
    expect(authManager.isAuthPaused()).toBe(true);
    const preserved = await db.queue.get("auth-err");
    expect(preserved?.blob).not.toBeNull();
  });

  it("checks storage quota warnings and deletes ONLY server-completed items when freeing space", async () => {
    expect(computeLowStorageWarning(850, 1000).isLow).toBe(true);
    expect(computeLowStorageWarning(90 * 1024 * 1024, 100 * 1024 * 1024).isLow).toBe(true);
    expect(computeLowStorageWarning(10 * 1024 * 1024, 2 * 1024 * 1024 * 1024).isLow).toBe(false);

    const db = getEvidenceDb();
    await putQueueItem(
      makeQueueItem({
        localId: "done-1",
        ownerUserId: 7,
        status: "PENDING_VERIFICATION",
        serverStatus: "PENDING_VERIFICATION",
      }),
      db,
    );
    await putQueueItem(
      makeQueueItem({ localId: "blocked-1", ownerUserId: 7, status: "BLOCKED" }),
      db,
    );
    await putQueueItem(
      makeQueueItem({ localId: "queued-1", ownerUserId: 7, status: "QUEUED" }),
      db,
    );

    const removed = await freeCompletedSpaceForUser(7, db);
    expect(removed).toBe(1);
    expect(await db.queue.get("done-1")).toBeUndefined();
    expect(await db.queue.get("blocked-1")).toBeDefined();
    expect(await db.queue.get("queued-1")).toBeDefined();
  });

  it("blocks capture without MEDIA consent and NEVER calls navigator.geolocation without GPS consent", async () => {
    useAuthStore.getState().setSession({
      accessToken: "fake-jwt",
      refreshToken: "fake-ref",
      user: {
        id: 7,
        name: "Assessor",
        email: "a@example.com",
        mobile: "9000000002",
        role: "ASSESSOR",
        status: "ACTIVE",
        language: "en",
      },
    });

    const geoSpy = vi.fn();
    Object.defineProperty(navigator, "geolocation", {
      configurable: true,
      value: { getCurrentPosition: geoSpy },
    });

    let mediaConsent = false;
    let gpsConsent = false;

    vi.spyOn(apiClient, "get").mockImplementation(async (url) => {
      if (url.includes("/checklist")) {
        return {
          data: {
            success: true,
            data: {
              assignment_id: 21,
              status: "IN_PROGRESS",
              version: 1,
              mode: "OFFLINE",
              scheduled_at: "2026-12-06T09:00:00Z",
              started_at: "2026-12-06T09:05:00Z",
              submitted_at: null,
              worker_name: "Lakshmi",
              qualification_id: 1,
              qualification_code: "QP-1",
              qualification_title: "Tailoring",
              qualification_version_id: 1,
              qualification_version: "1.0",
              is_illustrative: true,
              progress: {
                total_criteria: 1,
                entered_criteria: 0,
                mandatory_total: 1,
                mandatory_entered: 0,
                safety_critical_total: 0,
                safety_critical_entered: 0,
                needs_more_evidence_count: 0,
                needs_more_evidence_criteria: [],
              },
              tasks: [
                {
                  id: 10,
                  nos_id: 1,
                  nos_code: "NOS-01",
                  title: "Measuring",
                  sort_order: 1,
                  task_observations: [],
                  criteria: [
                    {
                      id: 101,
                      criterion_code: "PC-01",
                      description: "Take waist measurement",
                      scoring_type: "PASS_FAIL",
                      max_score: null,
                      required_level: null,
                      mandatory: true,
                      safety_critical: false,
                      allowed_outcomes: ["PASS", "FAIL"],
                      sort_order: 1,
                      rubric: null,
                      result: null,
                      observations: [],
                    },
                  ],
                },
              ],
              corrections: [],
            },
            error: null,
            traceId: "t1",
          },
        };
      }
      if (url.includes("/evidence-completeness")) {
        const comp: EvidenceCompletenessResponse = {
          assignment_id: 21,
          qualification_version_id: 1,
          media_consent_granted: mediaConsent,
          gps_consent_granted: gpsConsent,
          criteria_with_evidence: 0,
          total_criteria: 1,
          completeness_ratio: 0,
          criteria: [],
        };
        return { data: { success: true, data: comp, error: null, traceId: "t2" } };
      }
      if (url.includes("/assessments/21/evidence")) {
        return { data: { success: true, data: [], error: null, traceId: "t3" } };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/assessor/candidates/21/evidence?taskId=10&criterionId=101"]}>
          <ToastContainer />
          <Routes>
            <Route
              path="/assessor/candidates/:assignmentId/evidence"
              element={<EvidenceCapturePage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const blockedNotices = await screen.findAllByText(
      /capture and upload are blocked until the worker grants media consent/i,
    );
    expect(blockedNotices.length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("button", { name: /open camera/i })).toBeDisabled();

    // Grant MEDIA consent (still NO GPS consent) and select a document file
    mediaConsent = true;
    gpsConsent = false;
    await qc.invalidateQueries({ queryKey: ["assessor", "completeness", 21] });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /open camera/i })).toBeEnabled();
    });

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: /document/i }));
    const fileInput = screen.getByLabelText(/select doc file/i) as HTMLInputElement;
    const pdfFile = new File([new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d])], "doc.pdf", {
      type: "application/pdf",
    });
    await user.upload(fileInput, pdfFile);

    await screen.findByText("doc.pdf");
    // Rule verified: geolocation must NEVER be requested when gps_consent_granted === false
    expect(geoSpy).not.toHaveBeenCalled();
  });

  it("reconnects SSE with a fresh single-use ticket and falls back to polling on repeated errors", async () => {
    const tickets = ["ticket-one-123456", "ticket-two-123456", "ticket-three-1234"];
    const issueTicket = vi.fn(async () => ({
      ticket: tickets.shift() ?? "ticket-fallback-0",
      expires_in_seconds: 30,
    }));

    const openedUrls: string[] = [];
    const sources: Array<{
      emit: (type: string, data: string) => void;
      triggerError: () => void;
      closed: boolean;
    }> = [];

    const createEventSource = (url: string): EventSourceLike => {
      openedUrls.push(url);
      const handlers = new Map<string, (ev: MessageEvent<string>) => void>();
      const rec = {
        closed: false,
        onerror: null as ((ev: Event) => void) | null,
        addEventListener: (type: string, listener: (ev: MessageEvent<string>) => void) => {
          handlers.set(type, listener);
        },
        close: () => {
          rec.closed = true;
        },
        emit: (type: string, data: string) => {
          handlers.get(type)?.({ data } as MessageEvent<string>);
        },
        triggerError: () => {
          rec.onerror?.(new Event("error"));
        },
      };
      sources.push(rec);
      return rec;
    };

    const statusEvents: unknown[] = [];
    const fallbackStates: boolean[] = [];
    const client = new EvidenceSseClient({
      baseUrl: "http://localhost:8000/api/v1",
      issueTicket,
      createEventSource,
      maxSseFailuresBeforePolling: 2,
      pollIntervalMs: 1000,
      onStatusEvent: (ev) => statusEvents.push(ev),
      onFallbackPollingChange: (active) => fallbackStates.push(active),
    });

    client.start();
    await waitFor(() => expect(sources.length).toBe(1));
    expect(openedUrls[0]).toContain("ticket=ticket-one-123456");

    sources[0].emit("connected", '{"status":"listening"}');
    sources[0].emit(
      "evidence_status",
      '{"evidence_id":12,"assignment_id":42,"status":"PENDING_VERIFICATION","reason_code":null}',
    );
    expect(statusEvents).toHaveLength(1);

    // Server emits reconnect event -> client requests a brand-new ticket
    sources[0].emit("reconnect", '{"reason":"stream_lifetime_expired"}');
    await waitFor(() => expect(sources.length).toBe(2));
    expect(openedUrls[1]).toContain("ticket=ticket-two-123456");

    // Simulate consecutive SSE failures -> activates polling fallback
    sources[1].triggerError();
    await waitFor(() => expect(sources.length).toBe(3), { timeout: 3000 });
    sources[2].triggerError();
    await waitFor(() => expect(fallbackStates).toContain(true));

    client.stop();
  });
});
