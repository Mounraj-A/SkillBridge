import { apiClient } from "../../services/apiClient";
import { ApiEnvelope } from "../../services/errorMapper";
import { AuthUser } from "./store";

export interface LoginPayload {
  identifier: string;
  password: string;
  totp_code?: string;
}

export interface TokenPairData {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}

export interface RegisterPayload {
  name: string;
  mobile?: string;
  email?: string;
  password: string;
  language: string;
  consent_data: boolean;
  consent_version: string;
}

export interface RegisterData {
  user: AuthUser;
  otp_sent_to: string;
  message: string;
}

export async function loginRequest(payload: LoginPayload): Promise<TokenPairData> {
  const res = await apiClient.post<ApiEnvelope<TokenPairData>>("/auth/login", payload);
  if (!res.data.data) {
    throw new Error("Missing login response data");
  }
  return res.data.data;
}

export async function registerWorkerRequest(payload: RegisterPayload): Promise<RegisterData> {
  const res = await apiClient.post<ApiEnvelope<RegisterData>>("/auth/register", payload);
  if (!res.data.data) {
    throw new Error("Missing registration response data");
  }
  return res.data.data;
}

export async function verifyOtpRequest(payload: {
  target: string;
  purpose: "REGISTER_VERIFY" | "LOGIN_OTP" | "PASSWORD_RESET";
  code: string;
}): Promise<void> {
  await apiClient.post<ApiEnvelope<{ message: string }>>("/auth/otp/verify", payload);
}

export async function sendOtpRequest(payload: {
  target: string;
  purpose: "REGISTER_VERIFY" | "LOGIN_OTP" | "PASSWORD_RESET";
}): Promise<void> {
  await apiClient.post<ApiEnvelope<{ message: string }>>("/auth/otp/send", payload);
}

export async function forgotPasswordRequest(identifier: string): Promise<string> {
  const res = await apiClient.post<ApiEnvelope<{ message: string }>>("/auth/password/forgot", {
    identifier,
  });
  return res.data.data?.message ?? "Reset code requested.";
}

export async function resetPasswordRequest(payload: {
  identifier: string;
  code: string;
  new_password: string;
}): Promise<void> {
  await apiClient.post<ApiEnvelope<{ message: string }>>("/auth/password/reset", payload);
}

export async function logoutRequest(refreshToken: string): Promise<void> {
  await apiClient.post<ApiEnvelope<{ message: string }>>("/auth/logout", {
    refresh_token: refreshToken,
  });
}

export async function fetchMeRequest(): Promise<AuthUser> {
  const res = await apiClient.get<ApiEnvelope<AuthUser>>("/auth/me");
  if (!res.data.data) {
    throw new Error("Missing current user payload");
  }
  return res.data.data;
}
