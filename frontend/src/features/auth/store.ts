import { create } from "zustand";

export type UserRole = "WORKER" | "ASSESSOR" | "ADMIN" | "AWARDING_REVIEWER";

export function roleHomePath(role: UserRole): string {
  switch (role) {
    case "ADMIN":
      return "/admin";
    case "ASSESSOR":
      return "/assessor";
    case "AWARDING_REVIEWER":
      return "/reviewer";
    case "WORKER":
    default:
      return "/worker";
  }
}

export interface AuthUser {
  id: number;
  name: string;
  mobile: string | null;
  email: string | null;
  role: UserRole;
  status: string;
  language: string;
  otp_verified?: boolean;
  mfa_enabled?: boolean;
}

interface AuthState {
  // Security policy: Keep BOTH accessToken and refreshToken strictly in memory (never localStorage).
  // A full page reload clears this state and requires logging in again until HttpOnly cookie
  // refresh support is added in the security-hardening phase.
  accessToken: string | null;
  refreshToken: string | null;
  user: AuthUser | null;
  setSession: (payload: {
    accessToken: string;
    refreshToken: string;
    user: AuthUser;
  }) => void;
  setUser: (user: AuthUser) => void;
  clearSession: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  accessToken: null,
  refreshToken: null,
  user: null,
  setSession: ({ accessToken, refreshToken, user }) =>
    set({ accessToken, refreshToken, user }),
  setUser: (user) => set({ user }),
  clearSession: () => set({ accessToken: null, refreshToken: null, user: null }),
}));
