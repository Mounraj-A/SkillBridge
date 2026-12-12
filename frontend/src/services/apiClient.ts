import axios, { AxiosError, InternalAxiosRequestConfig } from "axios";

import { AuthUser, useAuthStore } from "../features/auth/store";
import { ApiEnvelope } from "./errorMapper";

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";

interface RetryableRequestConfig extends InternalAxiosRequestConfig {
  _retry?: boolean;
}

interface RefreshResponseData {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    "Content-Type": "application/json",
  },
});

const AUTH_SKIP_REFRESH_PATHS = [
  "/auth/login",
  "/auth/register",
  "/auth/refresh",
  "/auth/otp/",
  "/auth/password/",
];

let refreshInFlight: Promise<string | null> | null = null;

async function performTokenRefresh(): Promise<string | null> {
  const { refreshToken, clearSession, setSession } = useAuthStore.getState();
  if (!refreshToken) {
    clearSession();
    return null;
  }

  try {
    const response = await axios.post<ApiEnvelope<RefreshResponseData>>(
      `${API_BASE_URL}/auth/refresh`,
      { refresh_token: refreshToken },
      { headers: { "Content-Type": "application/json" } },
    );
    const data = response.data.data;
    if (!data) {
      clearSession();
      return null;
    }
    setSession({
      accessToken: data.access_token,
      refreshToken: data.refresh_token,
      user: data.user,
    });
    return data.access_token;
  } catch {
    clearSession();
    return null;
  }
}

apiClient.interceptors.request.use((config) => {
  const token = useAuthStore.getState().accessToken;
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const originalConfig = error.config as RetryableRequestConfig | undefined;
    const status = error.response?.status;
    const url = originalConfig?.url ?? "";

    const shouldSkip = AUTH_SKIP_REFRESH_PATHS.some((path) => url.includes(path));
    if (status === 401 && originalConfig && !originalConfig._retry && !shouldSkip) {
      originalConfig._retry = true;

      if (!refreshInFlight) {
        refreshInFlight = performTokenRefresh().finally(() => {
          refreshInFlight = null;
        });
      }

      const newToken = await refreshInFlight;
      if (newToken) {
        originalConfig.headers.Authorization = `Bearer ${newToken}`;
        return apiClient.request(originalConfig);
      }
    }

    return Promise.reject(error);
  },
);
