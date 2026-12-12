import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";

/**
 * Prerequisites:
 *   1. Built frontend served with PWA Service Worker active (`npm run build && npm run preview`)
 *      on http://localhost:5173 (Workbox `sw.js` precaches static shell for offline reload).
 *   2. Backend running & migrated at http://localhost:8000 (`docker compose up -d`).
 */
test.beforeAll(() => {
  const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
  execSync(
    'docker compose exec -T backend python -c "from scripts.upload_demo import _bootstrap_dev_in_progress_assignment; _bootstrap_dev_in_progress_assignment(\'assessor@skillbridge.local\')"',
    { cwd: repoRoot, stdio: "inherit" },
  );
});

test("assessor logs in online, prepares offline with passphrase, reloads offline, unlocks, scores locally, locks on inactivity, and sends zero API traffic offline", async ({
  page,
  context,
}) => {
  test.setTimeout(120_000);

  await page.clock.install();
  await page.clock.resume();

  // First visit + ensure Workbox SW is installed and controlling the page before going offline
  await page.goto("/login");
  const swActivated = await page.evaluate(async () => {
    if (!("serviceWorker" in navigator)) return false;
    const reg = await navigator.serviceWorker.ready;
    return Boolean(reg.active);
  });
  expect(swActivated).toBe(true);
  await page.reload();

  // Track API requests once offline mode begins
  let offlineActive = false;
  const apiRequestsWhileOffline: string[] = [];
  page.on("request", (req) => {
    if (offlineActive && req.url().includes("/api/")) {
      apiRequestsWhileOffline.push(`${req.method()} ${req.url()}`);
    }
  });

  // 1. Log in online & wait for /me verification + dashboard render before navigating
  await page.getByLabel(/mobile number or email/i).fill("assessor@skillbridge.local");
  await page.getByLabel(/^password/i).fill("AssessorDevPassword!2026");
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page.getByRole("heading", { name: /quick actions/i })).toBeVisible({
    timeout: 20_000,
  });

  // 2. Navigate to Offline Vault & Packages via Primary navigation
  await page
    .getByRole("complementary", { name: /primary navigation/i })
    .getByRole("link", { name: /offline vault & packages/i })
    .click();
  await expect(page).toHaveURL(/\/assessor\/offline/);
  await expect(page.getByRole("heading", { name: /offline vault & downloaded assessments/i })).toBeVisible();

  // 3. Configure offline passphrase & calibrate PBKDF2
  await page.locator("#vault-setup-pass").fill("FieldPin2026");
  await page.locator("#vault-setup-confirm").fill("FieldPin2026");
  await page.getByRole("button", { name: /set passphrase/i }).click();
  await expect(page.getByRole("button", { name: /download for offline/i }).first()).toBeEnabled({
    timeout: 20_000,
  });

  // 4. Download encrypted offline package (dismiss toast overlay if covering button)
  const closeToastBtn = page.getByRole("button", { name: /close notification/i });
  while ((await closeToastBtn.count()) > 0) {
    await closeToastBtn.first().click();
  }
  await page.getByRole("button", { name: /download for offline/i }).first().click();
  await expect(page.getByRole("button", { name: /open encrypted package/i }).first()).toBeVisible({
    timeout: 20_000,
  });

  // 5. Switch browser context offline and verify zero subsequent API calls
  offlineActive = true;
  await context.setOffline(true);
  await expect(page.getByTestId("connectivity-banner")).toContainText(/offline/i);

  // 6. Full page reload offline -> SW serves app shell cleanly, memory auth is wiped -> `/offline` vault unlock
  await page.reload();
  await expect(page.getByRole("heading", { name: /unlock encrypted offline vault/i })).toBeVisible({
    timeout: 20_000,
  });

  // 7. Unlock offline with passphrase
  await page.getByLabel(/offline passphrase/i).fill("FieldPin2026");
  await page.getByRole("button", { name: /^unlock$/i }).click();
  await expect(page.getByRole("button", { name: /open encrypted package/i }).first()).toBeVisible({
    timeout: 20_000,
  });
  while ((await closeToastBtn.count()) > 0) {
    await closeToastBtn.first().click();
  }

  // 8. Open package & score a criterion locally
  await page.getByRole("button", { name: /open encrypted package/i }).first().click();
  const scorer = page.getByTestId("offline-package-scorer");
  await expect(scorer).toBeVisible();
  await expect(scorer.getByTestId("not-synced-badge")).toBeVisible();
  await expect(scorer.getByRole("button", { name: /submit assessment/i })).toBeDisabled();

  const firstCard = scorer.locator("article").first();
  const rubricBtn = firstCard.locator("button", { hasText: /—/ }).first();
  if ((await rubricBtn.count()) > 0) {
    await rubricBtn.click();
  } else {
    const numInput = firstCard.locator("input[type='number']");
    if ((await numInput.count()) > 0) {
      await numInput.fill("3");
    } else {
      await firstCard.locator("button:not([disabled])").first().click();
    }
  }
  await firstCard.getByRole("button", { name: /save draft offline/i }).click();

  await expect(firstCard).toContainText(/local draft \(pending\)|saved locally/i);
  await expect(page.getByTestId("banner-pending-count")).toContainText(/[1-9]\d* pending offline/i);

  // 9. Advance clock past DEFAULT_INACTIVITY_LOCK_MS (5 minutes) and verify auto-lock
  await page.clock.fastForward("05:10");
  await expect(page.getByRole("heading", { name: /unlock encrypted offline vault/i })).toBeVisible({
    timeout: 15_000,
  });
  await expect(page.getByTestId("offline-package-scorer")).toHaveCount(0);

  // 10. Confirm zero API traffic was attempted while offline
  expect(apiRequestsWhileOffline).toEqual([]);
});
