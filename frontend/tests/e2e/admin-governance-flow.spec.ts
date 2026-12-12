import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, Page, test } from "@playwright/test";

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");

function runBackendPy(script: string): string {
  return execSync("docker compose exec -T backend python -", {
    cwd: REPO_ROOT,
    input: script,
    encoding: "utf-8",
    timeout: 45_000,
  }).trim();
}

async function loginAs(page: Page, identifier: string, password: string): Promise<void> {
  await page.goto("/login");
  await page.getByLabel(/Mobile number or email/i).fill(identifier);
  await page.getByLabel(/^Password/i).fill(password);
  await page.getByRole("button", { name: /^Sign In$/i }).click();
}

test("Admin P25 analytics, audit verify-chain, corrections, retention dry-run, settings & AI monitoring flow", async ({
  page,
}) => {
  runBackendPy(`
from scripts.seed_auth import seed_dev_accounts
from app.core.rate_limit import get_redis_client
seed_dev_accounts()
r = get_redis_client()
for pat in ("ratelimit:*", "analytics*"):
    keys = list(r.scan_iter(match=pat))
    if keys:
        r.delete(*keys)
`);

  await loginAs(page, "admin@skillbridge.local", "AdminDevPassword!2026");
  await page.waitForURL(/\/admin$/);
  await expect(page.getByText(/Governance & Suppressed Operations Summary/i)).toBeVisible();

  // Analytics page via sidebar navigation (in-memory token preserved)
  await page.getByRole("link", { name: /Gap Analytics/i }).click();
  await expect(page.getByRole("heading", { name: /Platform Analytics/i })).toBeVisible();
  await expect(page.getByText(/Small-cell protection active/i)).toBeVisible();
  await page.getByRole("button", { name: /Metric Definitions/i }).click();
  await expect(page.getByText(/Exact Metric Definitions/i)).toBeVisible();

  // Audit viewer + chain verification
  await page.getByRole("link", { name: /Audit Logs/i }).click();
  await expect(page.getByRole("heading", { name: /Audit Trail Viewer/i })).toBeVisible();
  await page.getByRole("button", { name: /Verify Hash Chain/i }).click();
  await expect(page.getByText(/Chain status:/i)).toBeVisible();

  // Maker-checker corrections
  await page.getByRole("link", { name: /^Corrections$/i }).click();
  await expect(page.getByRole("heading", { name: /Maker-Checker Corrections/i })).toBeVisible();

  // Retention page -> DRY_RUN & disabled EXECUTE banner
  await page.getByRole("link", { name: /Data Retention/i }).click();
  await expect(page.getByRole("heading", { name: /Data Retention Governance/i })).toBeVisible();
  await expect(page.getByText(/RETENTION_EXECUTE_ENABLED=false/i)).toBeVisible();
  await page.getByRole("button", { name: /^Run Dry-Run$/i }).click();
  await expect(page.getByText(/Retention Dry-Run Completed/i)).toBeVisible();

  // Settings & AI monitoring
  await page.getByRole("link", { name: /System Settings/i }).click();
  await expect(page.getByText(/apply to NEW sessions only/i)).toBeVisible();

  await page.getByRole("link", { name: /AI Monitoring/i }).click();
  await expect(page.getByRole("heading", { name: /AI Registry & Monitoring/i })).toBeVisible();
  await expect(page.getByText(/skill-gap/i).first()).toBeVisible();
});
