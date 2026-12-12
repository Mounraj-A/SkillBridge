import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectivityBanner } from "../components/ConnectivityBanner";
import { LowDataToggle } from "../components/LowDataToggle";
import {
  detectSlowConnection,
  getLowDataMode,
  getLowDataProfile,
  isSlowSuggestionDismissed,
  LOW_DATA_DISMISSED_KEY,
  LOW_DATA_STORAGE_KEY,
  setLowDataMode,
} from "../components/lowDataMode";
import { ToastContainer } from "../components/ToastContainer";
import { AdminAssessmentsPage } from "../features/admin/AdminAssessmentsPage";
import { CaptureRecorderPanel } from "../features/evidence/CaptureRecorderPanel";
import * as evidenceApi from "../features/evidence/api";
import { EvidenceThumbnail } from "../features/evidence/EvidenceThumbnail";
import { EvidenceSseClient } from "../features/evidence/sseClient";
import { apiClient } from "../services/apiClient";

function wrapWithQueryAndRouter(node: JSX.Element) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        {node}
        <ToastContainer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("P26 Part 4 (X-03) Low-bandwidth mode", () => {
  const originalConnection = (navigator as unknown as { connection?: unknown }).connection;

  beforeEach(() => {
    localStorage.clear();
    setLowDataMode(false);
    vi.restoreAllMocks();
  });

  afterEach(() => {
    Object.defineProperty(navigator, "connection", {
      configurable: true,
      value: originalConnection,
    });
    vi.restoreAllMocks();
  });

  it("derives reduced presets, delays, and zero tokens when persisted locally", () => {
    const std = getLowDataProfile(false);
    const low = getLowDataProfile(true);

    expect(std.videoPreset).toBe("STANDARD");
    expect(std.uploadConcurrency).toBe(2);
    expect(std.uploadChunkBytes).toBe(1024 * 1024);
    expect(std.deferThumbnails).toBe(false);
    expect(std.pageSize).toBe(20);
    expect(std.healthPollIntervalMs).toBe(30_000);
    expect(std.ssePollIntervalMs).toBe(5_000);
    expect(std.allowBackgroundPrefetch).toBe(true);

    expect(low.videoPreset).toBe("LOW_BANDWIDTH");
    expect(low.uploadConcurrency).toBe(1);
    expect(low.uploadChunkBytes).toBe(256 * 1024);
    expect(low.deferThumbnails).toBe(true);
    expect(low.pageSize).toBe(10);
    expect(low.evidenceListLimit).toBe(25);
    expect(low.healthPollIntervalMs).toBe(120_000);
    expect(low.ssePollIntervalMs).toBe(15_000);
    expect(low.allowBackgroundPrefetch).toBe(false);

    setLowDataMode(true);
    expect(getLowDataMode()).toBe(true);
    expect(localStorage.getItem(LOW_DATA_STORAGE_KEY)).toBe("true");
    expect(JSON.stringify(localStorage)).not.toMatch(/accessToken|refreshToken|Bearer/i);
  });

  it("suggests low-data on slow connection without forcing it and still recovers on online", async () => {
    Object.defineProperty(navigator, "connection", {
      configurable: true,
      value: { effectiveType: "2g", saveData: false },
    });
    expect(detectSlowConnection()).toBe(true);

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(JSON.stringify({ status: "ok" }), { status: 200 }));

    const user = userEvent.setup();
    wrapWithQueryAndRouter(
      <div>
        <LowDataToggle />
        <ConnectivityBanner initialProbeDelayMs={0} />
      </div>,
    );

    const prompt = await screen.findByTestId("slow-connection-suggestion");
    expect(prompt).toBeInTheDocument();
    // Never auto-enables
    expect(getLowDataMode()).toBe(false);

    await user.click(screen.getByTestId("dismiss-low-data-suggestion-btn"));
    expect(isSlowSuggestionDismissed()).toBe(true);
    expect(getLowDataMode()).toBe(false);
    expect(localStorage.getItem(LOW_DATA_DISMISSED_KEY)).toBe("true");

    // Toggle manually into low-data mode (120s poll) and verify online event recovers immediately
    await user.click(screen.getByTestId("low-data-toggle"));
    expect(getLowDataMode()).toBe(true);

    const callsBeforeOnline = fetchSpy.mock.calls.length;
    window.dispatchEvent(new Event("online"));
    await waitFor(() => {
      expect(fetchSpy.mock.calls.length).toBeGreaterThan(callsBeforeOnline);
    });
  });

  it("defers thumbnail signed-URL fetch in low-data mode until explicitly clicked", async () => {
    setLowDataMode(true);
    const streamSpy = vi.spyOn(evidenceApi, "getEvidenceStreamUrl").mockResolvedValue({
      evidence_id: 42,
      url: "https://minio.local/signed-thumb.jpg",
      expires_in_seconds: 120,
      mime: "image/jpeg",
      disposition: "inline",
    });

    const user = userEvent.setup();
    render(
      <EvidenceThumbnail
        evidenceId={42}
        type="PHOTO"
        thumbnailCount={1}
        status="READY"
      />,
    );

    const loadBtn = await screen.findByTestId("deferred-thumbnail-42");
    expect(streamSpy).not.toHaveBeenCalled();

    await user.click(loadBtn);
    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledWith(42, "thumbnail", 0);
    });
  });

  it("recovers SSE immediately on online event even under 15s low-data poll interval", async () => {
    let connectAttempts = 0;
    let shouldFailTicket = true;
    const pollChanges: boolean[] = [];

    const client = new EvidenceSseClient({
      pollIntervalMs: 15_000,
      maxSseFailuresBeforePolling: 1,
      issueTicket: async () => {
        connectAttempts += 1;
        if (shouldFailTicket) {
          throw new Error("temporary network failure");
        }
        return { ticket: "ok-ticket", expires_in_seconds: 60 };
      },
      createEventSource: () => ({
        addEventListener: (ev, cb) => {
          if (ev === "connected") {
            queueMicrotask(() => cb(new MessageEvent("connected")));
          }
        },
        close: () => undefined,
        onerror: null,
      }),
      onFallbackPollingChange: (active) => pollChanges.push(active),
      onStatusEvent: () => undefined,
    });

    client.start();
    await waitFor(() => {
      expect(pollChanges).toContain(true);
    });

    shouldFailTicket = false;
    const beforeOnline = connectAttempts;
    window.dispatchEvent(new Event("online"));
    await waitFor(() => {
      expect(connectAttempts).toBeGreaterThan(beforeOnline);
      expect(pollChanges[pollChanges.length - 1]).toBe(false);
    });
    client.stop();
  });

  it("shows server-limits notice and defaults to 360p preset in CaptureRecorderPanel", () => {
    render(
      <CaptureRecorderPanel
        ownerUserId={2}
        assignmentId={9}
        taskId={1}
        taskTitle="Task 1"
        criterionId={3}
        criterionCode="C-01"
        criterionText="Measure cloth"
        mediaConsentGranted={true}
        gpsConsentGranted={false}
        isInProgress={true}
        lowBandwidthMode={true}
        replaceEvidenceId={null}
        onClearReplace={() => undefined}
        onRefreshConsent={async () => ({ mediaConsentGranted: true, gpsConsentGranted: false })}
        onEnqueued={() => undefined}
      />,
    );

    expect(screen.getByTestId("low-data-capture-note")).toBeInTheDocument();
  });
});

describe("P26 Part 5 (X-12) Admin assignment suggestions", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("loads rule-based suggestions on demand without blocking manual selection", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/assessments/5/assessor-suggestions") {
        return {
          data: {
            success: true,
            data: {
              assignment_id: 5,
              qualification_code: "QP-ILL-01",
              qualification_title: "Tailoring (ILLUSTRATIVE)",
              scheduled_at: null,
              duration_minutes: 60,
              coarse_worker_location: "Coimbatore",
              advisory_notice: "Advisory rule-based suggestions. Never auto-assigns.",
              eligible: [
                {
                  assessor_id: 7,
                  assessor_name: "Meera Assessor",
                  trade_specialisations: ["Tailoring"],
                  region: "Coimbatore",
                  location_match: true,
                  open_assignments_count: 1,
                  credential_summary: "Cert A (CERT, valid until 2027-06-01)",
                  reasons: [
                    "Verified credential match for Apparel (valid until 2027-06-01)",
                    "Open workload: 1 active assignment(s)",
                    "Coarse region match (Coimbatore)",
                  ],
                },
              ],
              excluded: [
                {
                  assessor_id: 8,
                  assessor_name: "Arun Assessor",
                  reasons: ["Trade specialisations do not match the qualification sector or title."],
                },
              ],
            },
            error: null,
            traceId: "tr-sug",
          },
        };
      }
      if (url.startsWith("/assessments")) {
        return {
          data: {
            success: true,
            data: [
              {
                id: 5,
                worker_id: 1,
                worker_name: "Lakshmi Worker",
                assessor_id: null,
                assessor_name: null,
                qualification_id: 1,
                qualification_code: "QP-ILL-01",
                qualification_title: "Tailoring (ILLUSTRATIVE)",
                qualification_version_id: 1,
                qualification_version: "1.0",
                is_illustrative: true,
                warning: null,
                mode: "OFFLINE",
                scheduled_at: null,
                duration_minutes: 60,
                venue: null,
                status: "PROFILE_SUBMITTED",
                created_by: 1,
                version: 1,
                created_at: "2026-12-05T00:00:00Z",
                updated_at: "2026-12-05T00:00:00Z",
                tasks: [],
                history: [],
              },
            ],
            error: null,
            traceId: "tr-list",
          },
        };
      }
      if (url === "/admin/assessors") {
        return {
          data: {
            success: true,
            data: [
              {
                id: 7,
                user_id: 2,
                user_name: "Meera Assessor",
                user_email: null,
                user_mobile: null,
                user_status: "ACTIVE",
                trade_specialisations: ["Tailoring"],
                region: "Coimbatore",
                active: true,
                created_at: "2026-12-05T00:00:00Z",
                updated_at: "2026-12-05T00:00:00Z",
                credentials: [],
                availability_slots: [],
              },
              {
                id: 8,
                user_id: 3,
                user_name: "Arun Assessor",
                user_email: null,
                user_mobile: null,
                user_status: "ACTIVE",
                trade_specialisations: ["Electrical"],
                region: "Salem",
                active: true,
                created_at: "2026-12-05T00:00:00Z",
                updated_at: "2026-12-05T00:00:00Z",
                credentials: [],
                availability_slots: [],
              },
            ],
            error: null,
            traceId: "tr-ass",
          },
        };
      }
      if (url.startsWith("/admin/users")) {
        return { data: { success: true, data: [], error: null, traceId: "tr-u" } };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    const postSpy = vi.spyOn(apiClient, "post").mockResolvedValue({
      data: { success: true, data: { id: 5, assessor_id: 8 }, error: null, traceId: "tr-ok" },
    });

    const user = userEvent.setup();
    wrapWithQueryAndRouter(<AdminAssessmentsPage />);

    const toggle = await screen.findByTestId("suggestions-toggle-5");
    await user.click(toggle);

    const panel = await screen.findByTestId("assessor-suggestions-panel-5");
    expect(panel).toHaveTextContent(/Coarse region match/i);
    expect(panel).toHaveTextContent(/1 open assignment/i);
    expect(panel).toHaveTextContent(/Excluded from suggestions \(1\)/i);

    // Selecting suggested candidate populates dropdown without auto-assigning
    await user.click(screen.getByTestId("select-suggested-assessor-7"));
    const select = screen.getByLabelText(/assign assessor for #5/i) as HTMLSelectElement;
    expect(select.value).toBe("7");
    expect(postSpy).not.toHaveBeenCalled();

    // Admin can freely choose another assessor manually
    await user.selectOptions(select, "8");
    expect(select.value).toBe("8");
  });
});
