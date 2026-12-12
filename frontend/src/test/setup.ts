import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";

import "../i18n";
import { setAppLanguage } from "../i18n";
import { useToastStore } from "../components/toastStore";
import { useAuthStore } from "../features/auth/store";

beforeEach(() => {
  setAppLanguage("en");
  useAuthStore.getState().clearSession();
  useToastStore.getState().clearToasts();
  window.localStorage.removeItem("skillbridge_lang");
});

afterEach(() => {
  cleanup();
});
