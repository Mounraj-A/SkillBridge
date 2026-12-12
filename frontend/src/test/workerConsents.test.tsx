import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { WorkerProfilePage } from "../features/worker/WorkerProfilePage";
import { apiClient } from "../services/apiClient";

function renderProfilePage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <WorkerProfilePage />
        <ToastContainer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("WorkerProfilePage consents and privacy", () => {
  it("renders all 5 consent types and calls grant/revoke and deletion request", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/workers/me") {
        return {
          data: {
            success: true,
            data: {
              id: 1,
              user_id: 1,
              trade: "Tailoring",
              years_experience: 10,
              location: "Coimbatore",
              dob: null,
              gender: null,
              preferred_language: "ta",
              completion_percentage: 65,
              missing_items: [],
              created_at: "2026-12-04T00:00:00Z",
              updated_at: "2026-12-04T00:00:00Z",
            },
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
                DATA: {
                  id: 1,
                  user_id: 1,
                  consent_type: "DATA",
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
      throw new Error(`Unexpected GET ${url}`);
    });

    const postSpy = vi.spyOn(apiClient, "post").mockResolvedValue({
      data: {
        success: true,
        data: {
          id: 2,
          user_id: 1,
          consent_type: "AI",
          version: "1.0",
          granted: true,
          ip: null,
          device: null,
          created_at: "2026-12-04T00:00:00Z",
        },
        error: null,
        traceId: "t3",
      },
    });

    const deleteSpy = vi.spyOn(apiClient, "delete").mockResolvedValue({
      data: {
        success: true,
        data: {
          id: 1,
          worker_id: 1,
          user_id: 1,
          reason: null,
          status: "PENDING",
          requested_at: "2026-12-04T00:00:00Z",
          resolved_at: null,
        },
        error: null,
        traceId: "t4",
      },
    });

    const user = userEvent.setup();
    renderProfilePage();

    for (const type of ["DATA", "MEDIA", "GPS", "AI", "RESEARCH"]) {
      expect(await screen.findByTestId(`consent-card-${type}`)).toBeInTheDocument();
    }

    await user.click(screen.getByRole("button", { name: /revoke consent data/i }));
    expect(postSpy).toHaveBeenCalledWith("/consents", {
      consent_type: "DATA",
      version: "1.0",
      granted: false,
    });

    await user.click(screen.getByRole("button", { name: /grant consent ai/i }));
    expect(postSpy).toHaveBeenCalledWith("/consents", {
      consent_type: "AI",
      version: "1.0",
      granted: true,
    });

    await user.click(screen.getByRole("button", { name: /^request deletion$/i }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /submit deletion request/i }));
    expect(deleteSpy).toHaveBeenCalledWith("/workers/me", { data: undefined });

    vi.restoreAllMocks();
  });
});
