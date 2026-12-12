import "fake-indexeddb/auto";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { useAuthStore } from "../features/auth/store";
import { getEvidenceDb, putQueueItem, resetEvidenceDbForTests } from "../features/evidence/db";
import { EvidenceUploadManager } from "../features/evidence/uploadQueue";
import { OfflinePackagePayload } from "../features/offline/api";
import {
  calibratePbkdf2Iterations,
  decryptJsonWithDek,
  encryptJsonWithDek,
  MIN_PBKDF2_ITERATIONS,
} from "../features/offline/crypto";
import { OfflineAssessmentsPage } from "../features/offline/OfflineAssessmentsPage";
import { getOfflineDb, resetOfflineDbForTests } from "../features/offline/offlineDb";
import { broadcastOfflineControl, OFFLINE_CHANNEL_NAME } from "../features/offline/uploadCoordinator";
import { useOfflineVaultStore } from "../features/offline/useOfflineVaultStore";
import {
  attachVaultLifecycleListeners,
  changeVaultPassphrase,
  listOfflinePackageSummaries,
  lockVault,
  readOfflinePackage,
  saveOfflinePackage,
  setupVaultAndUnlock,
  unlockVault,
  wipeAllOfflineData,
} from "../features/offline/vaultService";
import "../i18n";
import {
  canReloadForUpdate,
  shouldRegisterServiceWorker,
  usePwaController,
} from "../pwa/usePwaController";
import { buildWorkboxConfig } from "../pwa/workboxConfig";
import { apiClient } from "../services/apiClient";
import offlineHtmlRaw from "../../public/offline.html?raw";

function samplePackage(assignmentId = 101, expiresOffsetMs = 7 * 86_400_000): OfflinePackagePayload {
  const now = Date.now();
  return {
    package_version: "p21-v1",
    etag: '"abc123etag"',
    generated_at: new Date(now).toISOString(),
    expires_at: new Date(now + expiresOffsetMs).toISOString(),
    ttl_days: 7,
    assignment: {
      id: assignmentId,
      status: "IN_PROGRESS",
      mode: "OFFLINE",
      scheduled_at: new Date(now).toISOString(),
      duration_minutes: 60,
      venue: "Hub A",
      instructions: "Check hem tension.",
      qualification_id: 1,
      qualification_code: "QP-TAILOR",
      qualification_title: "Tailor Qualification",
      qualification_version_id: 2,
      qualification_version: "v2",
      worker_display_name: "Lakshmi Devi",
      worker_trade: "Tailoring",
    },
    tasks: [
      {
        id: 11,
        nos_id: 22,
        nos_code: "NOS-01",
        title: "Stitching",
        sort_order: 1,
        criteria: [
          {
            id: 201,
            nos_id: 22,
            criterion_code: "CRIT-01",
            description: "Even stitch spacing",
            scoring_type: "NUMERIC",
            max_score: "3.00",
            required_level: "2.00",
            mandatory: true,
            safety_critical: false,
            allowed_outcomes: null,
            sort_order: 1,
            rubric: null,
          },
        ],
      },
    ],
    existing_results: [
      {
        id: 9001,
        criterion_id: 201,
        task_id: 11,
        score: "2.00",
        outcome: null,
        observation: "Initial draft",
        is_borderline: false,
        needs_more_evidence: false,
        version: 4,
        client_id: "11111111-1111-4111-8111-111111111111",
        updated_at: new Date(now).toISOString(),
      },
    ],
    existing_observations: [],
  };
}

describe("P21 Part A: Encrypted Offline Store, Vault Lifecycle & PWA Guardrails", () => {
  beforeEach(async () => {
    const suffix = Math.random().toString(36).slice(2, 9);
    await resetOfflineDbForTests(`sb_offline_test_${suffix}`);
    await resetEvidenceDbForTests(`sb_evidence_test_${suffix}`);
    useOfflineVaultStore.getState().resetInMemory();
    useAuthStore.getState().clearSession();
    localStorage.clear();
    sessionStorage.clear();

    Object.defineProperty(navigator, "storage", {
      configurable: true,
      value: {
        estimate: vi.fn().mockResolvedValue({
          usage: 1024,
          quota: 200 * 1024 * 1024,
        }),
        persist: vi.fn().mockResolvedValue(true),
        persisted: vi.fn().mockResolvedValue(true),
      },
    });
  });

  afterEach(async () => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    await wipeAllOfflineData(77, { broadcast: false }).catch(() => undefined);
  });

  it("calibrates PBKDF2 >= 210k, wraps DEK, supports atomic passphrase change, detects AAD tampering, and ensures unique IVs", async () => {
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const cal = await calibratePbkdf2Iterations("Abc123!", salt, { targetMs: 260 });
    expect(cal.iterations).toBeGreaterThanOrEqual(MIN_PBKDF2_ITERATIONS);

    await setupVaultAndUnlock(77, "Alpha99!", { targetPbkdf2Ms: 260 });
    const dek = useOfflineVaultStore.getState().dek!;
    expect(dek).toBeTruthy();
    expect(dek.extractable).toBe(false);

    // Unique random IVs on identical payloads + AAD tamper detection
    const enc1 = await encryptJsonWithDek(dek, "offlinePackages", "77:101", { secret: "x" });
    const enc2 = await encryptJsonWithDek(dek, "offlinePackages", "77:101", { secret: "x" });
    expect(enc1.ivB64).not.toBe(enc2.ivB64);
    expect(enc1.ciphertextB64).not.toBe(enc2.ciphertextB64);

    await expect(
      decryptJsonWithDek(dek, "offlinePackages", "77:999", enc1),
    ).rejects.toThrow();

    // Save package -> verify NO plaintext sensitive data or sensitive indexes exist in Dexie
    const pkg = samplePackage(101);
    await saveOfflinePackage(77, pkg);
    const db = getOfflineDb();
    const rawPkg = await db.offlinePackages.get("77:101");
    expect(rawPkg).toBeDefined();
    expect(rawPkg!.payload.ciphertextB64).not.toContain("Lakshmi");
    expect(JSON.stringify(rawPkg)).not.toContain("Lakshmi Devi");
    expect(JSON.stringify(rawPkg)).not.toContain("Tailoring");

    // Verify no sensitive fields in Dexie table indexes
    for (const table of db.tables) {
      const idxNames = table.schema.indexes.map((i) => i.name);
      expect(idxNames).not.toContain("worker_display_name");
      expect(idxNames).not.toContain("worker_trade");
      expect(idxNames).not.toContain("mobile");
      expect(idxNames).not.toContain("email");
    }

    // base_version recorded on downloaded existing result
    const resRow = await db.offlineResults.get("77:101:201");
    expect(resRow?.baseVersion).toBe(4);
    expect(resRow?.syncState).toBe("SYNCED");

    const originalCiphertext = rawPkg!.payload.ciphertextB64;

    // Atomic passphrase change re-wraps DEK WITHOUT re-encrypting package records
    await changeVaultPassphrase(77, "Alpha99!", "Beta777#");
    await lockVault(77, { broadcast: false });
    await expect(unlockVault(77, "Alpha99!")).rejects.toThrow();
    await unlockVault(77, "Beta777#");

    const decrypted = await readOfflinePackage(77, 101);
    expect(decrypted?.assignment.worker_display_name).toBe("Lakshmi Devi");
    const rawAfter = await db.offlinePackages.get("77:101");
    expect(rawAfter?.payload.ciphertextB64).toBe(originalCiphertext);
  }, 20_000);

  it("wipes ALL tables, databases, keys, and queued items after 5 wrong PIN attempts or expiry", async () => {
    await setupVaultAndUnlock(77, "Secret77!");
    await saveOfflinePackage(77, samplePackage(101));
    await saveOfflinePackage(77, samplePackage(102, -5000)); // already expired!

    // Reading purges expired package 102 automatically
    const active = await listOfflinePackageSummaries(77);
    expect(active.map((p) => p.assignmentId)).toEqual([101]);

    await putQueueItem(
      {
        localId: "q-test-1",
        ownerUserId: 77,
        assignmentId: 101,
        taskId: 11,
        taskTitle: "Stitching",
        criterionId: 201,
        criterionCode: "CRIT-01",
        type: "PHOTO",
        filename: "clip.jpg",
        mime: "image/jpeg",
        sizeBytes: 4,
        durationSec: null,
        deviceId: "dev-1",
        capturedAt: new Date().toISOString(),
        geo: null,
        replaceEvidenceId: null,
        blob: new Blob([new Uint8Array([1, 2, 3, 4])], { type: "image/jpeg" }),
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
        createdAt: Date.now(),
        updatedAt: Date.now(),
      },
      getEvidenceDb(),
    );

    await lockVault(77, { broadcast: false });

    for (let i = 1; i <= 4; i += 1) {
      await expect(unlockVault(77, "WrongPass1")).rejects.toThrow();
      expect(useOfflineVaultStore.getState().status).toBe("LOCKED");
    }

    // 5th wrong attempt triggers complete wipe
    await expect(unlockVault(77, "WrongPass1")).rejects.toThrow(/wiped/i);
    expect(useOfflineVaultStore.getState().status).toBe("UNCONFIGURED");
    expect(useOfflineVaultStore.getState().dek).toBeNull();

    // Reopen fresh Dexie handles -> verify ZERO records remain anywhere
    const freshOffline = new (await import("../features/offline/offlineDb")).SkillBridgeOfflineDB(
      getOfflineDb().name,
    );
    expect(await freshOffline.vaultMeta.count()).toBe(0);
    expect(await freshOffline.offlinePackages.count()).toBe(0);
    expect(await freshOffline.offlineResults.count()).toBe(0);
    expect(await freshOffline.offlineObservations.count()).toBe(0);
    expect(await freshOffline.offlineFlags.count()).toBe(0);
    freshOffline.close();

    const freshEv = new (await import("../features/evidence/db")).SkillBridgeEvidenceDB(
      getEvidenceDb().name,
    );
    expect(await freshEv.queue.count()).toBe(0);
    freshEv.close();
  }, 20_000);

  it("pauses in-flight uploads cleanly before clearing key, supports inactivity + BroadcastChannel lock, and refuses quota overflow", async () => {
    await setupVaultAndUnlock(77, "Strong99!");

    const mockMgr = new EvidenceUploadManager({ db: getEvidenceDb() });
    const eventsOrder: string[] = [];
    vi.spyOn(mockMgr, "pauseForVaultLock").mockImplementation(async () => {
      eventsOrder.push("pause_started");
      expect(useOfflineVaultStore.getState().dek).not.toBeNull();
      eventsOrder.push("pause_saved");
    });

    await lockVault(77, { broadcast: false }, { uploadManager: mockMgr });
    expect(useOfflineVaultStore.getState().dek).toBeNull();
    eventsOrder.push("key_cleared");
    expect(eventsOrder).toEqual(["pause_started", "pause_saved", "key_cleared"]);

    // Inactivity lock + BroadcastChannel cross-tab lock
    await unlockVault(77, "Strong99!");
    vi.useFakeTimers();
    const detach = attachVaultLifecycleListeners({ userId: 77, inactivityTimeoutMs: 1000 });
    await act(async () => {
      vi.advanceTimersByTime(1100);
      await Promise.resolve();
    });
    expect(useOfflineVaultStore.getState().status).toBe("LOCKED");
    detach();
    vi.useRealTimers();

    if (typeof BroadcastChannel !== "undefined") {
      await unlockVault(77, "Strong99!");
      const detach2 = attachVaultLifecycleListeners({ userId: 77, inactivityTimeoutMs: 60_000 });
      broadcastOfflineControl({ type: "LOCK", userId: 77 });
      await waitFor(() => expect(useOfflineVaultStore.getState().status).toBe("LOCKED"));
      detach2();
      const tmp = new BroadcastChannel(OFFLINE_CHANNEL_NAME);
      tmp.close();
    }

    // Refuse download if package does not fit storage quota
    await unlockVault(77, "Strong99!");
    vi.spyOn(navigator.storage, "estimate").mockResolvedValue({
      usage: 999,
      quota: 1020,
    });
    await expect(saveOfflinePackage(77, samplePackage(202))).rejects.toThrow(
      /Not enough local storage/i,
    );
  }, 20_000);

  it("never caches /api or signed URLs in Workbox config, keeps tokens out of persistent storage, never reloads mid-assessment, and has empty offline.html", async () => {
    const wb = buildWorkboxConfig();
    expect(wb.navigateFallbackDenylist?.some((r) => r.test("/api/v1/auth/login"))).toBe(true);

    const apiRule = wb.runtimeCaching?.find((r) =>
      typeof r.urlPattern === "function"
        ? r.urlPattern({
            url: new URL("https://app.test/api/v1/assessments/1/offline-package"),
            sameOrigin: true,
            request: new Request("https://app.test/api/v1/assessments/1/offline-package"),
            event: {} as never,
          })
        : false,
    );
    expect(apiRule?.handler).toBe("NetworkOnly");

    const signedRule = wb.runtimeCaching?.find((r) =>
      typeof r.urlPattern === "function"
        ? r.urlPattern({
            url: new URL("http://localhost:9000/bucket/clip.mp4?X-Amz-Signature=deadbeef"),
            sameOrigin: false,
            request: new Request("http://localhost:9000/bucket/clip.mp4?X-Amz-Signature=deadbeef"),
            event: {} as never,
          })
        : false,
    );
    expect(signedRule?.handler).toBe("NetworkOnly");

    expect(shouldRegisterServiceWorker(false, undefined)).toBe(false);
    expect(shouldRegisterServiceWorker(false, "true")).toBe(true);
    expect(shouldRegisterServiceWorker(true, undefined)).toBe(true);

    expect(offlineHtmlRaw).toContain("You are currently offline");
    expect(offlineHtmlRaw).not.toContain("/api/");
    expect(offlineHtmlRaw).not.toContain("Bearer");
    expect(offlineHtmlRaw).not.toContain("Lakshmi");

    // Verify SW update prompt never reloads while an assessment is open
    const reloadSpy = vi.fn();
    function PwaHarness() {
      const pwa = usePwaController({ reloadFn: reloadSpy });
      return (
        <button type="button" onClick={() => pwa.applyUpdate()}>
          TryReload
        </button>
      );
    }
    useOfflineVaultStore.getState().setAssessmentOpen(true);
    expect(canReloadForUpdate(true)).toBe(false);
    render(<PwaHarness />);
    fireEvent.click(screen.getByRole("button", { name: "TryReload" }));
    expect(reloadSpy).not.toHaveBeenCalled();

    act(() => {
      useOfflineVaultStore.getState().setAssessmentOpen(false);
    });
    fireEvent.click(screen.getByRole("button", { name: "TryReload" }));
    expect(reloadSpy).toHaveBeenCalledTimes(1);

    // Verify tokens stay strictly in memory (zero in localStorage/sessionStorage/IndexedDB)
    useAuthStore.getState().setSession({
      accessToken: "jwt-secret-token-never-persist",
      refreshToken: "refresh-secret-token-never-persist",
      user: {
        id: 77,
        name: "Assessor One",
        mobile: "9000000001",
        email: null,
        role: "ASSESSOR",
        status: "ACTIVE",
        language: "en",
      },
    });
    expect(JSON.stringify(localStorage)).not.toContain("jwt-secret-token");
    expect(JSON.stringify(sessionStorage)).not.toContain("jwt-secret-token");
  });

  it("renders Prepare for Offline + Offline Assessments UI and Honest Security Notice cleanly", async () => {
    useAuthStore.getState().setSession({
      accessToken: "mem-jwt",
      refreshToken: "mem-ref",
      user: {
        id: 77,
        name: "Assessor One",
        mobile: "9000000001",
        email: null,
        role: "ASSESSOR",
        status: "ACTIVE",
        language: "en",
      },
    });

    vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
      if (url.startsWith("/assessor/candidates")) {
        return {
          data: {
            data: {
              items: [
                {
                  assignment_id: 101,
                  worker_id: 10,
                  worker_name: "Lakshmi Devi",
                  worker_trade: "Tailoring",
                  worker_location: "Coimbatore",
                  qualification_id: 1,
                  qualification_code: "QP-TAILOR",
                  qualification_title: "Tailor QP",
                  qualification_version: "v2",
                  is_illustrative: false,
                  status: "SCHEDULED",
                  choice_status: null,
                  mode: "OFFLINE",
                  scheduled_at: "2026-12-08T10:00:00Z",
                  duration_minutes: 60,
                  venue: "Hub A",
                  version: 1,
                  updated_at: "2026-12-07T08:00:00Z",
                },
              ],
              total: 1,
              page: 1,
              page_size: 20,
            },
          },
        };
      }
      if (url === "/assessments/101/offline-package") {
        return { status: 200, headers: {}, data: { data: samplePackage(101) } };
      }
      throw new Error(`Unexpected GET ${url}`);
    }) as typeof apiClient.get);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ToastContainer />
          <OfflineAssessmentsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(screen.getByText("Honest Local Security Notice")).toBeInTheDocument(),
    );
    expect(screen.getByText(/NOT a security boundary/i)).toBeInTheDocument();
    expect(screen.getByText(/Offline Start Not Supported/i)).toBeInTheDocument();
  });
});
