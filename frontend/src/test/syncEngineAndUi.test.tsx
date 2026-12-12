import "fake-indexeddb/auto";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectivityBanner } from "../components/ConnectivityBanner";
import { ToastContainer } from "../components/ToastContainer";
import { ValidatableCriterion } from "../features/assessments/sharedValidation";
import { useAuthStore } from "../features/auth/store";
import { resetEvidenceDbForTests } from "../features/evidence/db";
import { OfflinePackagePayload } from "../features/offline/api";
import { getOfflineDb, resetOfflineDbForTests } from "../features/offline/offlineDb";
import {
  getOfflinePendingSummary,
  loadOfflineResultsForAssignment,
  saveOfflineCriterionResult,
  saveOfflineObservation,
} from "../features/offline/offlineScoringService";
import { OfflineSyncPage } from "../features/offline/OfflineSyncPage";
import {
  SyncConflictAssessorRead,
  SyncPushRequest,
  SyncPushResponse,
} from "../features/offline/syncApi";
import * as syncApi from "../features/offline/syncApi";
import * as syncEngineMod from "../features/offline/syncEngine";
import { resolveConflictAndSyncLocal, runSyncAll } from "../features/offline/syncEngine";
import { runWithExclusiveSyncLock } from "../features/offline/uploadCoordinator";
import { useOfflineVaultStore } from "../features/offline/useOfflineVaultStore";
import { useSyncStore } from "../features/offline/useSyncStore";
import { lockVault, saveOfflinePackage, setupVaultAndUnlock } from "../features/offline/vaultService";
import "../i18n";
import { API_BASE_URL } from "../services/apiClient";

function buildTestPackage(status: "IN_PROGRESS" | "CANCELLED" = "IN_PROGRESS"): OfflinePackagePayload {
  const now = Date.now();
  return {
    package_version: "p22-v1",
    etag: '"sync-etag-1"',
    generated_at: new Date(now).toISOString(),
    expires_at: new Date(now + 7 * 86_400_000).toISOString(),
    ttl_days: 7,
    assignment: {
      id: 801,
      status,
      mode: "OFFLINE",
      scheduled_at: new Date(now).toISOString(),
      duration_minutes: 60,
      venue: "Workshop B",
      instructions: "Follow lock-out tag-out.",
      qualification_id: 1,
      qualification_code: "QP-ELEC",
      qualification_title: "Electrician",
      qualification_version_id: 11,
      qualification_version: "v2",
      worker_display_name: "K. Worker",
      worker_trade: "Electrician",
    },
    tasks: [
      {
        id: 31,
        nos_id: 31,
        nos_code: "NOS-E1",
        title: "Wiring Inspection",
        sort_order: 1,
        criteria: [
          {
            id: 401,
            nos_id: 31,
            criterion_code: "E1-C1",
            description: "Continuous score check",
            scoring_type: "NUMERIC",
            max_score: 10,
            required_level: null,
            mandatory: true,
            safety_critical: false,
            allowed_outcomes: null,
            sort_order: 1,
            rubric: null,
          },
          {
            id: 402,
            nos_id: 31,
            criterion_code: "E1-C2",
            description: "Pass fail safety",
            scoring_type: "PASS_FAIL",
            max_score: null,
            required_level: null,
            mandatory: true,
            safety_critical: true,
            allowed_outcomes: ["PASS", "FAIL"],
            sort_order: 2,
            rubric: null,
          },
        ],
      },
    ],
    existing_results: [
      {
        id: 1,
        criterion_id: 401,
        task_id: 31,
        score: 5,
        outcome: null,
        observation: "Initial baseline",
        is_borderline: false,
        needs_more_evidence: false,
        version: 1,
        client_id: "initial-client-401",
        updated_at: new Date(now - 60_000).toISOString(),
      },
    ],
    existing_observations: [],
  };
}

describe("P22 Sync engine, Web Lock, and Conflict Resolution UI", () => {
  beforeEach(async () => {
    const suffix = `${Date.now()}_${Math.random().toString(16).slice(2)}`;
    await resetOfflineDbForTests(`sb_p22_off_${suffix}`);
    await resetEvidenceDbForTests(`sb_p22_ev_${suffix}`);
    useOfflineVaultStore.getState().resetInMemory();
    useSyncStore.getState().resetSyncState();
    useAuthStore.setState({
      user: {
        id: 77,
        role: "ASSESSOR",
        name: "A. Assessor",
        mobile: "9000000002",
        email: "assessor@skillbridge.local",
        language: "en",
        status: "ACTIVE",
      },
      accessToken: "mem-jwt-token",
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("retries transient 5xx with jittered backoff keeping identical client_batch_id & client_ids, and enforces combined RESULT_UPSERT vs FLAGS_SET", async () => {
    await setupVaultAndUnlock(77, "SyncPin!2026", { targetPbkdf2Ms: 5 });
    const pkg = buildTestPackage("IN_PROGRESS");
    await saveOfflinePackage(77, pkg);

    const crit1 = pkg.tasks[0].criteria[0] as ValidatableCriterion;
    const crit2 = pkg.tasks[0].criteria[1] as ValidatableCriterion;

    // 1. Edit BOTH score and flags on crit1 -> single RESULT_UPSERT carrying both
    const r1 = await saveOfflineCriterionResult({
      userId: 77,
      assignmentId: 801,
      taskId: 31,
      criterion: crit1,
      draft: { score: "8", observation: "Updated score+flag" },
      isBorderline: true,
      needsMoreEvidence: false,
    });
    expect(r1.ok).toBe(true);
    if (r1.ok) expect(r1.entry.pending_op_type).toBe("RESULT_UPSERT");

    // 2. Edit crit2 too, will later verify flag-only on SYNCED produces FLAGS_SET
    await saveOfflineCriterionResult({
      userId: 77,
      assignmentId: 801,
      taskId: 31,
      criterion: crit2,
      draft: { outcome: "PASS" },
      isBorderline: false,
      needsMoreEvidence: false,
    });

    const sentBatches: SyncPushRequest[] = [];
    const sleeps: number[] = [];
    let attempt = 0;

    const pushFn = vi.fn(async (req: SyncPushRequest): Promise<SyncPushResponse> => {
      sentBatches.push(req);
      attempt += 1;
      if (attempt === 1) {
        const err = new Error("Server error") as Error & { status?: number };
        err.status = 502;
        throw err;
      }
      return {
        batch_id: 10,
        client_batch_id: req.client_batch_id,
        assignment_id: req.assignment_id,
        status: "APPLIED",
        counts: { applied: 2, conflicts: 0, rejected: 0, duplicates: 0 },
        results: req.operations.map((op) => ({
          client_id: op.client_id,
          op_type: op.op_type,
          outcome: "APPLIED",
          reason_code: null,
          message: null,
          server_version_after: op.criterion_id === 401 ? 2 : 1,
          conflict_id: null,
        })),
      };
    });

    const res1 = await runSyncAll(77, {
      pushFn,
      pullFn: vi.fn(async () => ({ notModified: true as const, etag: '"sync-etag-1"' })),
      listConflictsFn: vi.fn(async () => []),
      sleepFn: async (ms) => {
        sleeps.push(ms);
      },
      randomFn: () => 0.5,
      baseRetryDelayMs: 100,
    });

    expect(res1.ran).toBe(true);
    expect(res1.appliedCount).toBe(2);
    expect(sleeps).toEqual([100]); // 100 * (0.75 + 0.5 * 0.5)
    expect(sentBatches).toHaveLength(2);
    expect(sentBatches[0].client_batch_id).toBe(sentBatches[1].client_batch_id);
    expect(sentBatches[0].operations).toHaveLength(2);
    const crit1Op = sentBatches[0].operations.find((o) => o.criterion_id === 401);
    expect(crit1Op?.op_type).toBe("RESULT_UPSERT");
    expect(crit1Op?.is_borderline).toBe(true);
    expect(crit1Op?.score).toBe(8);

    // 3. Now change ONLY a flag on already-SYNCED crit2 -> must emit FLAGS_SET with fresh client_id
    const r2FlagOnly = await saveOfflineCriterionResult({
      userId: 77,
      assignmentId: 801,
      taskId: 31,
      criterion: crit2,
      draft: { outcome: "PASS" },
      isBorderline: true,
      needsMoreEvidence: true,
    });
    expect(r2FlagOnly.ok).toBe(true);
    if (r2FlagOnly.ok) {
      expect(r2FlagOnly.entry.pending_op_type).toBe("FLAGS_SET");
      expect(r2FlagOnly.entry.base_version).toBe(1);
    }

    const flagBatches: SyncPushRequest[] = [];
    await runSyncAll(77, {
      pushFn: async (req) => {
        flagBatches.push(req);
        return {
          batch_id: 11,
          client_batch_id: req.client_batch_id,
          assignment_id: req.assignment_id,
          status: "APPLIED",
          counts: { applied: 1, conflicts: 0, rejected: 0, duplicates: 0 },
          results: req.operations.map((op) => ({
            client_id: op.client_id,
            op_type: op.op_type,
            outcome: "APPLIED",
            reason_code: null,
            message: null,
            server_version_after: 2,
            conflict_id: null,
          })),
        };
      },
      pullFn: vi.fn(async () => ({ notModified: true as const, etag: '"sync-etag-1"' })),
      listConflictsFn: vi.fn(async () => []),
    });

    expect(flagBatches[0].operations).toHaveLength(1);
    expect(flagBatches[0].operations[0].op_type).toBe("FLAGS_SET");
    expect(flagBatches[0].operations[0].is_borderline).toBe(true);
    expect(flagBatches[0].operations[0].needs_more_evidence).toBe(true);

    const summary = await getOfflinePendingSummary(77);
    expect(summary.allSyncedClean).toBe(true);
    expect(summary.totalPendingCount).toBe(0);
  });

  it("handles 401 pause, 429 rate-limit pause, locked vault 'Unlock to sync', and partial batch confirmation", async () => {
    await setupVaultAndUnlock(77, "SyncPin!2026", { targetPbkdf2Ms: 5 });
    const pkg = buildTestPackage("IN_PROGRESS");
    await saveOfflinePackage(77, pkg);

    await saveOfflineCriterionResult({
      userId: 77,
      assignmentId: 801,
      taskId: 31,
      criterion: pkg.tasks[0].criteria[0] as ValidatableCriterion,
      draft: { score: "9" },
      isBorderline: false,
      needsMoreEvidence: false,
    });
    await saveOfflineObservation({
      userId: 77,
      assignmentId: 801,
      taskId: 31,
      criterionId: null,
      text: "Refused note after submission",
    });

    // 401 pauses cleanly without deleting local edits
    const r401 = await runSyncAll(77, {
      pushFn: async () => {
        const err = new Error("Unauthorized") as Error & { status?: number };
        err.status = 401;
        throw err;
      },
    });
    expect(r401.reason).toBe("PAUSED_AUTH");
    expect(useSyncStore.getState().status).toBe("PAUSED_AUTH");
    expect((await getOfflinePendingSummary(77)).totalPendingCount).toBe(2);

    // 429 pauses cleanly with RATE_LIMITED
    const r429 = await runSyncAll(77, {
      pushFn: async () => {
        const err = new Error("Too many requests") as Error & { status?: number };
        err.status = 429;
        throw err;
      },
    });
    expect(r429.reason).toBe("RATE_LIMITED");
    expect(useSyncStore.getState().status).toBe("RATE_LIMITED");

    // Partial confirmation: first op APPLIED, second op CONFLICT
    const rPartial = await runSyncAll(77, {
      pushFn: async (req) => ({
        batch_id: 22,
        client_batch_id: req.client_batch_id,
        assignment_id: req.assignment_id,
        status: "PARTIAL",
        counts: { applied: 1, conflicts: 1, rejected: 0, duplicates: 0 },
        results: req.operations.map((op) =>
          op.op_type === "RESULT_UPSERT"
            ? {
                client_id: op.client_id,
                op_type: op.op_type,
                outcome: "APPLIED",
                reason_code: null,
                message: null,
                server_version_after: 2,
                conflict_id: null,
              }
            : {
                client_id: op.client_id,
                op_type: op.op_type,
                outcome: "CONFLICT",
                reason_code: "ASSIGNMENT_NOT_IN_PROGRESS",
                message: "Assignment closed",
                server_version_after: null,
                conflict_id: 99,
              },
        ),
      }),
      pullFn: async () => ({ notModified: true as const, etag: '"sync-etag-1"' }),
      listConflictsFn: async () => [],
    });
    expect(rPartial.appliedCount).toBe(1);
    expect(rPartial.conflictCount).toBe(1);
    const localAfter = await loadOfflineResultsForAssignment(77, 801);
    expect(localAfter[401].sync_state).toBe("SYNCED");
    expect(localAfter[401].base_version).toBe(2);
    const sumAfter = await getOfflinePendingSummary(77);
    expect(sumAfter.conflictCount).toBe(1);
    expect(sumAfter.allSyncedClean).toBe(false);

    // Locked vault pauses sync with PAUSED_LOCKED ("Unlock to sync")
    await lockVault(77, { broadcast: false });
    const rLocked = await runSyncAll(77, { pushFn: vi.fn() });
    expect(rLocked.reason).toBe("PAUSED_LOCKED");
    expect(useSyncStore.getState().status).toBe("PAUSED_LOCKED");
  });

  it("enforces Web Lock exclusivity for sync loop", async () => {
    const originalLocks = navigator.locks;
    let activeLocks = 0;
    let overlapDetected = false;

    Object.defineProperty(navigator, "locks", {
      configurable: true,
      value: {
        request: async (_name: string, opts: LockOptions, cb: (lock: Lock | null) => Promise<void>) => {
          if (opts.ifAvailable && activeLocks > 0) {
            return cb(null);
          }
          activeLocks += 1;
          if (activeLocks > 1) overlapDetected = true;
          try {
            return await cb({ name: _name, mode: "exclusive" });
          } finally {
            activeLocks -= 1;
          }
        },
      },
    });

    try {
      let ranSecond = true;
      const p1 = runWithExclusiveSyncLock(async () => {
        ranSecond = await runWithExclusiveSyncLock(async () => {
          // should not execute concurrently
        });
      });
      await p1;
      expect(ranSecond).toBe(false);
      expect(overlapDetected).toBe(false);
    } finally {
      Object.defineProperty(navigator, "locks", { configurable: true, value: originalLocks });
    }
  });

  it("renders Conflict UI side-by-side values, blocked correction notice, Copy note text button, all resolutions, and ConnectivityBanner counts", async () => {
    await setupVaultAndUnlock(77, "SyncPin!2026", { targetPbkdf2Ms: 5 });
    const pkg = buildTestPackage("CANCELLED");
    await saveOfflinePackage(77, pkg);
    await saveOfflineObservation({
      userId: 77,
      assignmentId: 801,
      taskId: 31,
      criterionId: null,
      text: "Preserved observation note on cancelled assessment",
    });

    const obsConflict: SyncConflictAssessorRead = {
      id: 501,
      assignment_id: 801,
      criterion_id: null,
      task_id: 31,
      criterion_code: null,
      criterion_description: null,
      assignment_status: "CANCELLED",
      op_type: "OBSERVATION_APPEND",
      client_id: "obs-client-1",
      reason_code: "ASSIGNMENT_NOT_IN_PROGRESS",
      server_snapshot: { status: "CANCELLED" },
      client_snapshot: { text: "Preserved observation note on cancelled assessment" },
      status: "OPEN",
      resolution: null,
      resolved_by: null,
      resolved_at: null,
      resolution_note: null,
      correction_allowed: false,
      correction_blocked_reason:
        "Official corrections are only supported for scored results on SUBMITTED_BY_ASSESSOR assignments (current status: CANCELLED).",
      created_at: new Date().toISOString(),
    };

    const resultConflict: SyncConflictAssessorRead = {
      id: 502,
      assignment_id: 801,
      criterion_id: 401,
      task_id: 31,
      criterion_code: "E1-C1",
      criterion_description: "Continuous score check",
      assignment_status: "IN_PROGRESS",
      op_type: "RESULT_UPSERT",
      client_id: "res-client-401",
      reason_code: "VERSION_MISMATCH",
      server_snapshot: { version: 2, score: 7, observation: "Device A score" },
      client_snapshot: { base_version: 1, score: 9, observation: "Device B score" },
      status: "OPEN",
      resolution: null,
      resolved_by: null,
      resolved_at: null,
      resolution_note: null,
      correction_allowed: false,
      correction_blocked_reason:
        "Official corrections apply only after an assessment reaches SUBMITTED_BY_ASSESSOR (current status: IN_PROGRESS). Use Keep Server, Discard, or Apply My Value as New instead.",
      created_at: new Date().toISOString(),
    };

    let conflictsState = [obsConflict, resultConflict];
    vi.spyOn(syncApi, "listSyncConflicts").mockImplementation(async (params) =>
      params?.status === "RESOLVED" ? [] : conflictsState,
    );
    const resolveSpy = vi.spyOn(syncApi, "resolveSyncConflict").mockImplementation(async (id, payload) => {
      const target = conflictsState.find((c) => c.id === id)!;
      conflictsState = conflictsState.filter((c) => c.id !== id);
      return {
        conflict: { ...target, status: "RESOLVED", resolution: payload.resolution },
        server_version_after: 3,
        correction_id: null,
        replayed: false,
      };
    });
    vi.spyOn(syncApi, "pullSyncAssignment").mockResolvedValue({
      notModified: true,
      etag: '"sync-etag-1"',
    });

    const writeTextSpy = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: writeTextSpy },
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const syncPageView = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/assessor/sync"]}>
          <ToastContainer />
          <Routes>
            <Route path="/assessor/sync" element={<OfflineSyncPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("conflict-card-501")).toBeInTheDocument();
      expect(screen.getByTestId("conflict-card-502")).toBeInTheDocument();
    });

    // Side-by-side comparison and blocked correction reason visible
    expect(screen.getByTestId("conflict-server-502")).toHaveTextContent(/Device A score/i);
    expect(screen.getByTestId("conflict-local-502")).toHaveTextContent(/Device B score/i);
    expect(screen.getByTestId("correction-blocked-501")).toHaveTextContent(/CANCELLED/i);
    expect(screen.queryByTestId("resolve-correction-501")).not.toBeInTheDocument();
    expect(screen.queryByTestId("resolve-apply-new-501")).not.toBeInTheDocument();

    // Copy note text works before Discard
    fireEvent.click(screen.getByTestId("copy-note-501"));
    expect(writeTextSpy).toHaveBeenCalledWith(
      "Preserved observation note on cancelled assessment",
    );

    fireEvent.click(screen.getByTestId("resolve-discard-501"));
    await waitFor(() => {
      expect(resolveSpy).toHaveBeenCalledWith(501, {
        resolution: "DISCARDED",
        note: null,
      });
    });

    // Resolve result conflict with APPLY_LOCAL_AS_NEW + note
    fireEvent.change(screen.getByTestId("conflict-note-input-502"), {
      target: { value: "Verified backup measurement" },
    });
    fireEvent.click(screen.getByTestId("resolve-apply-new-502"));
    await waitFor(() => {
      expect(resolveSpy).toHaveBeenCalledWith(502, {
        resolution: "APPLY_LOCAL_AS_NEW",
        note: "Verified backup measurement",
      });
    });

    // Unmount sync page cleanly and verify ConnectivityBanner auto-sync + "All changes saved to the server"
    syncPageView.unmount();
    const db = getOfflineDb();
    await db.syncMeta.put({
      ownerUserId: 77,
      lastSyncedAt: Date.now(),
      pendingBatches: {},
    });
    await db.offlineObservations.clear();
    await db.offlineResults.clear();

    const autoSyncSpy = vi.spyOn(syncEngineMod, "runSyncAll").mockResolvedValue({
      ran: true,
      reason: "COMPLETED",
      appliedCount: 0,
      conflictCount: 0,
      rejectedCount: 0,
      duplicateCount: 0,
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("ok", { status: 200 }));
    render(
      <MemoryRouter>
        <ConnectivityBanner initialProbeDelayMs={0} />
      </MemoryRouter>,
    );
    await waitFor(
      () => {
        expect(screen.getByTestId("banner-all-saved")).toHaveTextContent(
          /all changes saved to the server/i,
        );
      },
      { timeout: 5000 },
    );
    // Simulate returning from offline -> online reconnect triggers automatic sync
    window.dispatchEvent(new Event("offline"));
    window.dispatchEvent(new Event("online"));
    await waitFor(() => {
      expect(autoSyncSpy).toHaveBeenCalledWith(77);
    });
    expect(screen.getByText(/last synced:/i)).toBeInTheDocument();
    expect(`${API_BASE_URL}`.length > 0).toBe(true);
  });

  it("reconciles 409 fresh_conflict_id cleanly when APPLY_LOCAL_AS_NEW hits concurrent change", async () => {
    await setupVaultAndUnlock(77, "SyncPin!2026", { targetPbkdf2Ms: 5 });
    const pkg = buildTestPackage("IN_PROGRESS");
    await saveOfflinePackage(77, pkg);
    const crit1 = pkg.tasks[0].criteria[0] as ValidatableCriterion;
    await saveOfflineCriterionResult({
      userId: 77,
      assignmentId: 801,
      taskId: 31,
      criterion: crit1,
      draft: { score: "9" },
      isBorderline: false,
      needsMoreEvidence: false,
    });

    const conflict: SyncConflictAssessorRead = {
      id: 700,
      assignment_id: 801,
      criterion_id: 401,
      task_id: 31,
      criterion_code: "E1-C1",
      criterion_description: "Continuous score check",
      assignment_status: "IN_PROGRESS",
      op_type: "RESULT_UPSERT",
      client_id: "c-old",
      reason_code: "VERSION_MISMATCH",
      server_snapshot: { version: 2, score: 6 },
      client_snapshot: { base_version: 1, score: 9 },
      status: "OPEN",
      resolution: null,
      resolved_by: null,
      resolved_at: null,
      resolution_note: null,
      correction_allowed: false,
      correction_blocked_reason: null,
      created_at: new Date().toISOString(),
    };

    const res = await resolveConflictAndSyncLocal({
      userId: 77,
      conflict,
      resolution: "APPLY_LOCAL_AS_NEW",
      note: "Apply v3 attempt",
      deps: {
        resolveConflictFn: async () => {
          throw {
            status: 409,
            response: {
              data: {
                error: {
                  code: "CONFLICT",
                  message: "Server changed again",
                  details: { fresh_conflict_id: 701 },
                },
              },
            },
          };
        },
      },
    });
    expect(res.ok).toBe(false);
    if (!res.ok) {
      expect(res.freshConflictId).toBe(701);
    }
    const localAfter = await loadOfflineResultsForAssignment(77, 801);
    expect(localAfter[401].sync_state).toBe("CONFLICT");
    expect(localAfter[401].conflict_id).toBe(701);
  });
});
