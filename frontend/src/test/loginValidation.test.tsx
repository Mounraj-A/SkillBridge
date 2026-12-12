import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError, AxiosHeaders } from "axios";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { AppProviders } from "../app/providers";
import { AppRoutes } from "../app/routes";
import * as authApi from "../features/auth/api";
import { useAuthStore } from "../features/auth/store";
import { apiClient } from "../services/apiClient";

function renderLogin() {
  return render(
    <AppProviders>
      <MemoryRouter initialEntries={["/login"]}>
        <AppRoutes />
      </MemoryRouter>
    </AppProviders>,
  );
}

describe("LoginPage validation and error handling", () => {
  it("shows validation errors on empty submission and does not call API", async () => {
    const loginSpy = vi.spyOn(authApi, "loginRequest");
    const user = userEvent.setup();
    renderLogin();

    await user.click(screen.getByRole("button", { name: /sign in/i }));

    expect(screen.getByText(/please enter your mobile number or email/i)).toBeInTheDocument();
    expect(screen.getByText(/please enter your password/i)).toBeInTheDocument();
    expect(loginSpy).not.toHaveBeenCalled();
    loginSpy.mockRestore();
  });

  it("validates minimum password length", async () => {
    const loginSpy = vi.spyOn(authApi, "loginRequest");
    const user = userEvent.setup();
    renderLogin();

    await user.type(screen.getByLabelText(/mobile number or email/i), "9000000003");
    await user.type(screen.getByLabelText(/^password/i), "short");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    expect(screen.getByText(/password must be at least 8 characters/i)).toBeInTheDocument();
    expect(loginSpy).not.toHaveBeenCalled();
    loginSpy.mockRestore();
  });

  it("stores tokens in memory only (not localStorage) and navigates on login", async () => {
    const mockUser = {
      id: 3,
      name: "Lakshmi Worker (ILLUSTRATIVE)",
      mobile: "9000000003",
      email: "lakshmi@skillbridge.local",
      role: "WORKER" as const,
      status: "ACTIVE",
      language: "ta",
    };

    const loginSpy = vi.spyOn(authApi, "loginRequest").mockResolvedValue({
      access_token: "jwt-in-memory-only",
      refresh_token: "refresh-in-memory-only",
      token_type: "bearer",
      expires_in: 900,
      user: mockUser,
    });
    const meSpy = vi.spyOn(authApi, "fetchMeRequest").mockResolvedValue(mockUser);
    const getSpy = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/workers/me") {
        return {
          data: {
            success: true,
            data: { id: 1, user_id: 3, completion_percentage: 20, missing_items: [] },
            error: null,
            traceId: "t-prof",
          },
        };
      }
      return { data: { success: true, data: [], error: null, traceId: "t-list" } };
    });

    const user = userEvent.setup();
    renderLogin();

    await user.type(screen.getByLabelText(/mobile number or email/i), "lakshmi@skillbridge.local");
    await user.type(screen.getByLabelText(/^password/i), "WorkerDevPassword!2026");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    expect(await screen.findByRole("heading", { name: /welcome, lakshmi/i })).toBeInTheDocument();
    expect(useAuthStore.getState().accessToken).toBe("jwt-in-memory-only");
    expect(useAuthStore.getState().refreshToken).toBe("refresh-in-memory-only");
    expect(window.localStorage.getItem("accessToken")).toBeNull();
    expect(window.localStorage.getItem("refreshToken")).toBeNull();

    loginSpy.mockRestore();
    meSpy.mockRestore();
    getSpy.mockRestore();
  });

  it("maps 401/429 envelope errors to friendly toast with collapsible traceId details", async () => {
    const axiosErr = new AxiosError(
      "Unauthorized",
      "ERR_BAD_REQUEST",
      undefined,
      undefined,
      {
        status: 401,
        statusText: "Unauthorized",
        headers: new AxiosHeaders(),
        config: { headers: new AxiosHeaders() },
        data: {
          success: false,
          data: null,
          error: { code: "UNAUTHORIZED", message: "Invalid credentials" },
          traceId: "trace-login-fail-42",
        },
      },
    );

    const loginSpy = vi.spyOn(authApi, "loginRequest").mockRejectedValue(axiosErr);
    const user = userEvent.setup();
    renderLogin();

    await user.type(screen.getByLabelText(/mobile number or email/i), "nobody@skillbridge.local");
    await user.type(screen.getByLabelText(/^password/i), "WrongPassword!99");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    expect(
      await screen.findByText(/invalid credentials or expired session/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/trace-login-fail-42/i)).toBeInTheDocument();

    loginSpy.mockRestore();
  });
});
