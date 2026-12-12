import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { WorkerQualificationsPage } from "../features/worker/WorkerQualificationsPage";
import { apiClient } from "../services/apiClient";

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <WorkerQualificationsPage />
        <ToastContainer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("WorkerQualificationsPage", () => {
  it("shows empty states when AI consent or confirmed skills are missing", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/consents") {
        return {
          data: { success: true, data: { current: {}, history: [] }, error: null, traceId: "t1" },
        };
      }
      if (url === "/workers/me/skills") {
        return { data: { success: true, data: [], error: null, traceId: "t2" } };
      }
      if (url === "/qualifications/match/latest") {
        return {
          data: {
            success: true,
            data: {
              run_id: null,
              reused_cached_run: false,
              no_strong_match: true,
              message: "No suggested matches recorded yet.",
              disclaimer: "Suggestions only.",
              suggestions: [],
            },
            error: null,
            traceId: "t3",
          },
        };
      }
      if (url === "/workers/me/qualification-choice") {
        return { data: { success: true, data: null, error: null, traceId: "t4" } };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    const firstRender = renderPage();
    expect(
      await screen.findByText(
        /these are suggestions to help your assessor\. they do not mean you are eligible or approved\./i,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/qualification matching requires active ai consent/i)).toBeInTheDocument();
    expect(screen.getByText(/confirm skills first to generate qualification suggestions/i)).toBeInTheDocument();
    firstRender.unmount();

    vi.restoreAllMocks();
  });

  it("renders suggestions, compares two options side by side, chooses one, and requests review", async () => {
    const matchResponse = {
      run_id: "run-abc",
      reused_cached_run: false,
      no_strong_match: false,
      message: "Generated 2 suggested qualification match(es) for review.",
      disclaimer: "Suggestions only.",
      suggestions: [
        {
          id: 11,
          run_id: "run-abc",
          qualification_id: 1,
          qualification_version_id: 101,
          qualification_code: "QP-ILLUSTRATIVE-001",
          qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
          nsqf_level: null,
          sector: "Apparel & Tailoring (ILLUSTRATIVE)",
          version: "1.0",
          is_illustrative: true,
          score: 0.84,
          band: "STRONG",
          trade_hint_matched: true,
          matched_nos: [
            {
              nos_id: 1,
              nos_code: "NOS-ILL-01",
              nos_title: "Fabric measurement",
              matched_skill_id: 5,
              matched_skill_name: "Fabric measurement",
              matched_criterion_code: "PC-01",
              strength: 0.96,
            },
          ],
          unmatched_nos: [
            { nos_id: 2, nos_code: "NOS-ILL-05", nos_title: "Workplace safety", best_strength: 0.1 },
          ],
          input_skill_ids: [5],
          model_name: "paraphrase-multilingual-MiniLM-L12-v2",
          model_version: "1.0.0",
          engine_version: "p9-v1",
          explanation: "Matched 1 of 2 NOS.",
          created_at: "2026-12-04T00:00:00Z",
        },
        {
          id: 12,
          run_id: "run-abc",
          qualification_id: 2,
          qualification_version_id: 202,
          qualification_code: "QP-ILLUSTRATIVE-002",
          qualification_title: "Garment Finishing Assistant (ILLUSTRATIVE)",
          nsqf_level: null,
          sector: "Apparel & Tailoring (ILLUSTRATIVE)",
          version: "1.0",
          is_illustrative: true,
          score: 0.42,
          band: "PARTIAL",
          trade_hint_matched: true,
          matched_nos: [],
          unmatched_nos: [
            { nos_id: 3, nos_code: "NOS-FIN-01", nos_title: "Buttoning", best_strength: 0.15 },
          ],
          input_skill_ids: [5],
          model_name: "paraphrase-multilingual-MiniLM-L12-v2",
          model_version: "1.0.0",
          engine_version: "p9-v1",
          explanation: "Partial suggestion.",
          created_at: "2026-12-04T00:00:00Z",
        },
      ],
    };

    let currentChoice: unknown = null;

    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/consents") {
        return {
          data: {
            success: true,
            data: {
              current: {
                AI: {
                  id: 1,
                  user_id: 3,
                  consent_type: "AI",
                  version: "1.0",
                  granted: true,
                  ip: null,
                  device: null,
                  created_at: "2026-12-04T00:00:00Z",
                },
              },
              history: [],
            },
            error: null,
            traceId: "t1",
          },
        };
      }
      if (url === "/workers/me/skills") {
        return {
          data: {
            success: true,
            data: [
              {
                id: 5,
                worker_id: 1,
                skill_name: "Fabric measurement",
                source: "MANUAL",
                confidence: null,
                status: "CONFIRMED",
                created_at: "2026-12-04T00:00:00Z",
                updated_at: "2026-12-04T00:00:00Z",
              },
            ],
            error: null,
            traceId: "t2",
          },
        };
      }
      if (url === "/qualifications/match/latest") {
        return { data: { success: true, data: matchResponse, error: null, traceId: "t3" } };
      }
      if (url === "/workers/me/qualification-choice") {
        return { data: { success: true, data: currentChoice, error: null, traceId: "t4" } };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => {
      if (url === "/workers/me/qualification-choice") {
        currentChoice = {
          id: 99,
          worker_id: 1,
          qualification_version_id: 101,
          qualification_id: 1,
          qualification_code: "QP-ILLUSTRATIVE-001",
          qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
          nsqf_level: null,
          is_illustrative: true,
          version: "1.0",
          chosen_version_status: "ACTIVE",
          chosen_version_is_active: true,
          match_id: 11,
          status: "CHOSEN",
          note: null,
          created_at: "2026-12-04T00:00:00Z",
          updated_at: "2026-12-04T00:00:00Z",
        };
        return { data: { success: true, data: currentChoice, error: null, traceId: "t5" } };
      }
      if (url === "/workers/me/qualification-choice/request-review") {
        currentChoice = {
          ...(currentChoice as Record<string, unknown>),
          status: "REVIEW_REQUESTED",
        };
        return { data: { success: true, data: currentChoice, error: null, traceId: "t6" } };
      }
      throw new Error(`Unexpected POST ${url}`);
    });

    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText(/QP-ILLUSTRATIVE-001/i)).toBeInTheDocument();
    expect(screen.getByText(/STRONG SUGGESTED MATCH \(0\.84\)/i)).toBeInTheDocument();

    // Side-by-side comparison of the two cards
    const compareButtons = screen.getAllByRole("button", { name: /^compare$/i });
    await user.click(compareButtons[0]);
    await user.click(compareButtons[1]);
    expect(screen.getByRole("heading", { name: /side-by-side comparison/i })).toBeInTheDocument();

    // Choose the first suggestion and request assessor review
    const chooseButtons = screen.getAllByRole("button", { name: /choose suggestion/i });
    await user.click(chooseButtons[0]);
    expect(postSpy).toHaveBeenCalledWith("/workers/me/qualification-choice", {
      qualification_version_id: 101,
      match_id: 11,
      note: undefined,
    });

    const reviewBtn = await screen.findByRole("button", { name: /request assessor review/i });
    await user.click(reviewBtn);
    expect(postSpy).toHaveBeenCalledWith(
      "/workers/me/qualification-choice/request-review",
      undefined,
    );

    vi.restoreAllMocks();
  });
});
