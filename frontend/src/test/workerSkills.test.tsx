import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError, AxiosHeaders } from "axios";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import * as workerApi from "../features/worker/api";
import { WorkerSkillsPage } from "../features/worker/WorkerSkillsPage";
import { apiClient } from "../services/apiClient";
import { mapApiError } from "../services/errorMapper";

function renderSkillsPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <WorkerSkillsPage />
        <ToastContainer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("WorkerSkillsPage", () => {
  it("blocks AI extraction when AI consent is missing and links to consents", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/consents") {
        return {
          data: { success: true, data: { current: {}, history: [] }, error: null, traceId: "t1" },
        };
      }
      return { data: { success: true, data: [], error: null, traceId: "t2" } };
    });

    renderSkillsPage();

    expect(
      await screen.findByText(/ai skill extraction requires active ai consent/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /go to consents/i })).toHaveAttribute(
      "href",
      "/worker/profile#consents",
    );
    vi.restoreAllMocks();
  });

  it("extracts from saved experience, reloads skills by id, and sends full list on confirm/edit/remove/add", async () => {
    const exp: workerApi.WorkExperience = {
      id: 7,
      worker_id: 1,
      trade: "Tailoring",
      role_title: "Tailor",
      employer_name: null,
      years_experience: 10,
      daily_activities: null,
      original_description: "I measure fabric and stitch blouses.",
      status: "SUBMITTED",
      created_at: "2026-12-04T00:00:00Z",
      updated_at: "2026-12-04T00:00:00Z",
    };

    const proposedSkills: workerApi.WorkerSkill[] = [
      {
        id: 101,
        worker_id: 1,
        skill_name: "Fabric measurement",
        source: "AI",
        confidence: 0.94,
        status: "DECLARED",
        created_at: "2026-12-04T00:00:00Z",
        updated_at: "2026-12-04T00:00:00Z",
      },
      {
        id: 102,
        worker_id: 1,
        skill_name: "Basic stitching",
        source: "AI",
        confidence: 0.91,
        status: "DECLARED",
        created_at: "2026-12-04T00:00:00Z",
        updated_at: "2026-12-04T00:00:00Z",
      },
    ];

    let serverSkills: workerApi.WorkerSkill[] = [];
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/workers/me/experience") {
        return { data: { success: true, data: [exp], error: null, traceId: "t1" } };
      }
      if (url === "/consents") {
        return {
          data: {
            success: true,
            data: {
              current: {
                AI: {
                  id: 1,
                  user_id: 1,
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
            traceId: "t2",
          },
        };
      }
      if (url === "/workers/me/skills") {
        return { data: { success: true, data: serverSkills, error: null, traceId: "t3" } };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => {
      if (url === "/ai/extract-skills") {
        serverSkills = proposedSkills;
        return {
          data: {
            success: true,
            data: {
              extraction_id: 55,
              detected_language: "en",
              model_name: "rule-based",
              model_version: "1.0.0",
              used_fallback: false,
              input_reference: "experience:7",
              skills: [
                { name: "Fabric measurement", confidence: 0.94, source_span: "measure fabric" },
                { name: "Basic stitching", confidence: 0.91, source_span: "stitch blouses" },
              ],
              created_at: "2026-12-04T00:00:00Z",
            },
            error: null,
            traceId: "t4",
          },
        };
      }
      throw new Error(`Unexpected POST ${url}`);
    });

    const putSpy = vi.spyOn(apiClient, "put").mockResolvedValue({
      data: {
        success: true,
        data: [
          { ...proposedSkills[0], status: "CONFIRMED" },
          { ...proposedSkills[1], status: "REMOVED" },
          {
            id: 103,
            worker_id: 1,
            skill_name: "Custom piping",
            source: "MANUAL",
            confidence: null,
            status: "DECLARED",
            created_at: "2026-12-04T00:00:00Z",
            updated_at: "2026-12-04T00:00:00Z",
          },
        ],
        error: null,
        traceId: "t5",
      },
    });

    const user = userEvent.setup();
    renderSkillsPage();

    expect(
      await screen.findByText(/declared by you, not yet verified/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /extract skills with ai/i }));
    expect(postSpy).toHaveBeenCalledWith("/ai/extract-skills", {
      text: "I measure fabric and stitch blouses.",
      input_reference: "experience:7",
    });

    const confirmBtns = await screen.findAllByRole("button", { name: /^confirm$/i });
    await user.click(confirmBtns[0]);
    const removeBtns = screen.getAllByRole("button", { name: /^remove$/i });
    await user.click(removeBtns[1]);

    await user.type(screen.getByPlaceholderText(/type a skill name/i), "Custom piping");
    await user.click(screen.getByRole("button", { name: /add skill/i }));

    await user.click(screen.getByRole("button", { name: /save skill changes/i }));

    expect(putSpy).toHaveBeenCalledWith("/workers/me/skills", {
      skills: [
        {
          id: 101,
          skill_name: "Fabric measurement",
          source: "AI",
          confidence: 0.94,
          status: "CONFIRMED",
        },
        {
          id: 102,
          skill_name: "Basic stitching",
          source: "AI",
          confidence: 0.91,
          status: "REMOVED",
        },
        {
          skill_name: "Custom piping",
          source: "MANUAL",
          confidence: null,
          status: "DECLARED",
        },
      ],
    });

    vi.restoreAllMocks();
  });

  it("maps backend CONSENT_REQUIRED responses to the friendly consent toast message", async () => {
    const makeConsentAxiosError = (missing: string[], traceId: string) =>
      new AxiosError("Forbidden", "ERR_BAD_REQUEST", undefined, undefined, {
        status: 403,
        statusText: "Forbidden",
        headers: new AxiosHeaders(),
        config: { headers: new AxiosHeaders() },
        data: {
          success: false,
          data: null,
          error: {
            code: "CONSENT_REQUIRED",
            message: `Active consent required: ${missing.join(", ")}`,
            details: { missing_consents: missing },
          },
          traceId,
        },
      });

    // 1. Direct errorMapper verification for MEDIA+AI, AI-only, and generic fallback
    expect(mapApiError(makeConsentAxiosError(["AI", "MEDIA"], "tr-media")).message).toMatch(
      /voice recording and transcription require both media and ai consent/i,
    );
    expect(mapApiError(makeConsentAxiosError(["DATA"], "tr-data")).message).toMatch(
      /required consent is missing or revoked/i,
    );

    // 2. End-to-end toast verification when POST /ai/extract-skills returns 403 CONSENT_REQUIRED
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/workers/me/experience") {
        return {
          data: {
            success: true,
            data: [
              {
                id: 7,
                worker_id: 1,
                trade: "Tailoring",
                role_title: "Tailor",
                employer_name: null,
                years: 3,
                daily_activities: null,
                original_description: "I measure fabric and stitch blouses.",
                status: "SUBMITTED",
                created_at: "2026-12-04T00:00:00Z",
                updated_at: "2026-12-04T00:00:00Z",
              },
            ],
            error: null,
            traceId: "t1",
          },
        };
      }
      if (url === "/consents") {
        return {
          data: {
            success: true,
            data: {
              current: {
                AI: {
                  id: 1,
                  user_id: 1,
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
            traceId: "t2",
          },
        };
      }
      if (url === "/workers/me/skills") {
        return { data: { success: true, data: [], error: null, traceId: "t3" } };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    vi.spyOn(apiClient, "post").mockRejectedValue(
      makeConsentAxiosError(["AI"], "trace-consent-ai"),
    );

    const user = userEvent.setup();
    renderSkillsPage();

    await user.click(await screen.findByRole("button", { name: /extract skills with ai/i }));
    expect(
      await screen.findByText(/ai skill extraction requires active ai consent/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/trace-consent-ai/i)).toBeInTheDocument();

    vi.restoreAllMocks();
  });
});
