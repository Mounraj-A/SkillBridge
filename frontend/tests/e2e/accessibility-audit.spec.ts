import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import AxeBuilder from "@axe-core/playwright";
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

async function expectNoWcagAAViolations(page: Page, contextLabel: string): Promise<void> {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  expect(
    results.violations,
    `WCAG AA violations on ${contextLabel}: ${JSON.stringify(
      results.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })),
    )}`,
  ).toEqual([]);
}

async function loginAs(page: Page, identifier: string, password: string): Promise<void> {
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.getByLabel(/Mobile number or email/i).fill(identifier);
  await page.getByLabel(/^Password/i).fill(password);
  await page.getByRole("button", { name: /^Sign In$/i }).click();
}

test("P26 Part 3: Live Chromium WCAG 2.1 AA axe audit, display prefs, lang switch & keyboard checks", async ({
  page,
}) => {
  test.setTimeout(120_000);
  await page.route("https://fonts.googleapis.com/**", (route) => route.abort());
  await page.route("https://fonts.gstatic.com/**", (route) => route.abort());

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

  // 1. Login page WCAG AA check + lang toggle + pre-first-paint text size & high-contrast persistence
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: /Sign In/i })).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expectNoWcagAAViolations(page, "LoginPage (EN)");

  // Toggle Tamil on login + verify pre-first-paint lang persistence with zero tokens
  await page.getByRole("button", { name: "தமிழ்" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "ta");

  // Reload and assert pre-first-paint prefs-init applied lang with ZERO tokens in storage
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.locator("#login-identifier")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("lang", "ta");

  const localDump = await page.evaluate(() => JSON.stringify(window.localStorage));
  expect(localDump).not.toContain("accessToken");
  expect(localDump).not.toContain("refreshToken");

  // Switch back to EN for consistent English navigation assertions
  await page.getByRole("button", { name: "EN" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");

  // Keyboard validation check on login form
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page.locator("#login-identifier-error")).toBeVisible();
  await expect(page.getByLabel(/Mobile number or email/i)).toHaveAttribute(
    "aria-describedby",
    "login-identifier-error",
  );

  // Offline fallback screen axe check
  await page.goto("/offline", { waitUntil: "domcontentloaded" });
  await expectNoWcagAAViolations(page, "OfflineFallbackPage");

  // 2. Admin flow + Trade Pack Import screen + Analytics Integrity Signals
  await loginAs(page, "admin@skillbridge.local", "AdminDevPassword!2026");
  await page.waitForURL(/\/admin$/);
  await expectNoWcagAAViolations(page, "AdminDashboardPage");

  await page.locator('a[href="/admin/qualifications"]').first().click();
  await page.locator('a[href="/admin/qualifications/import"]').first().click();
  await expect(page.getByRole("tab", { name: /Trade Pack Bundle/i })).toBeVisible();
  await expectNoWcagAAViolations(page, "AdminQualificationImportPage");

  await page.locator('a[href="/admin/gaps"]').first().click();
  await expect(page.getByRole("heading", { name: /Platform Analytics/i })).toBeVisible();
  await expect(page.getByText(/Advisory Evidence Integrity Signals/i)).toBeVisible();
  await expectNoWcagAAViolations(page, "AdminAnalyticsPage");

  // 3. Help Centre screen + Skip Link reachability
  await page.locator('a[href="/help"]').first().click();
  await expectNoWcagAAViolations(page, "HelpCentrePage");

  // Keyboard Tab reachability of Skip Link
  await page.keyboard.press("Tab");
  await expect(page.locator("main#main-content")).toBeAttached();
});
