import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { AppProviders } from "../app/providers";
import { AppRoutes } from "../app/routes";
import { useAuthStore } from "../features/auth/store";
import { apiClient } from "../services/apiClient";

function renderAt(initialPath: string) {
  return render(
    <AppProviders>
      <MemoryRouter initialEntries={[initialPath]}>
        <AppRoutes />
      </MemoryRouter>
    </AppProviders>,
  );
}

describe("RoleGuard and navigation routing", () => {
  it("redirects unauthenticated users from protected routes to /login", () => {
    for (const path of ["/worker", "/assessor", "/admin"]) {
      const { unmount } = renderAt(path);
      expect(screen.getByRole("heading", { name: /sign in to skillbridge ai/i })).toBeInTheDocument();
      unmount();
    }
  });

  it("redirects a WORKER away from /admin back to /worker", async () => {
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
              completion_percentage: 50,
              missing_items: ["data_consent"],
              created_at: "2026-12-04T00:00:00Z",
              updated_at: "2026-12-04T00:00:00Z",
            },
            error: null,
            traceId: "t1",
          },
        };
      }
      return {
        data: { success: true, data: [], error: null, traceId: "t2" },
      };
    });

    useAuthStore.getState().setSession({
      accessToken: "mem-access-token",
      refreshToken: "mem-refresh-token",
      user: {
        id: 1,
        name: "Lakshmi (ILLUSTRATIVE)",
        mobile: "9000000003",
        email: "lakshmi@skillbridge.local",
        role: "WORKER",
        status: "ACTIVE",
        language: "ta",
      },
    });

    renderAt("/admin");
    expect(await screen.findByRole("heading", { name: /welcome, lakshmi/i })).toBeInTheDocument();
    expect(screen.getByTestId("connectivity-banner")).toBeInTheDocument();
    vi.restoreAllMocks();
  });

  it("renders Assessor dashboard with name, role, and assessor nav items", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: {
        success: true,
        data: {
          assigned: 2,
          pending: 1,
          scheduled: 1,
          in_progress: 0,
          completed: 0,
          reassessment_requested: 0,
          unread_notifications: 0,
          pending_evidence_verification: 0,
          pending_evidence_verification_available: false,
          pending_evidence_verification_note: "Not available yet.",
        },
        error: null,
        traceId: "t-assessor-dash",
      },
    });

    useAuthStore.getState().setSession({
      accessToken: "mem-access-token",
      refreshToken: "mem-refresh-token",
      user: {
        id: 2,
        name: "Assessor User",
        mobile: "9000000002",
        email: "assessor@skillbridge.local",
        role: "ASSESSOR",
        status: "ACTIVE",
        language: "en",
      },
    });

    renderAt("/assessor");
    expect(await screen.findByRole("heading", { name: /welcome, assessor user/i })).toBeInTheDocument();
    expect(screen.getAllByText(/assigned candidates/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/evidence capture/i).length).toBeGreaterThan(0);
    vi.restoreAllMocks();
  });

  it("switches language between English and Tamil and persists only language in localStorage", async () => {
    const user = userEvent.setup();
    renderAt("/login");

    await user.click(screen.getByRole("button", { name: "தமிழ்" }));
    expect(window.localStorage.getItem("skillbridge_lang")).toBe("ta");
    expect(document.documentElement.lang).toBe("ta");
    expect(screen.getByRole("button", { name: /உள்நுழை/i })).toBeInTheDocument();
  });
});
