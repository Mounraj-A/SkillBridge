import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";

/**
 * Prerequisites:
 *   1. Full Docker Compose stack running (`docker compose up -d`) with
 *      postgres, redis, minio, backend, clamd, celery-media, and frontend healthy.
 *   2. Alembic migrations applied (`docker compose exec backend alembic upgrade head`).
 *
 * Keeps tokens strictly in memory (zero full page reload mid-flow; React Router links only).
 */
test.beforeAll(() => {
  const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
  execSync("docker compose exec -T backend python -m scripts.upload_demo", {
    cwd: repoRoot,
    stdio: "inherit",
  });
});

test("assessor opens processed clip, adds segment tag, verifies it, and sees verified count update", async ({
  page,
}) => {
  test.setTimeout(90_000);

  await page.goto("/login");
  await page.getByLabel(/mobile number or email/i).fill("assessor@skillbridge.local");
  await page.getByLabel(/^password/i).fill("AssessorDevPassword!2026");
  await page.getByRole("button", { name: /sign in/i }).click();

  await expect(page.getByRole("heading", { name: /welcome, assessor/i })).toBeVisible();

  // Navigate to Verification Queue via Primary navigation (no page reload)
  await page
    .getByRole("complementary", { name: /primary navigation/i })
    .getByRole("link", { name: /verification/i })
    .click();

  await expect(page.getByRole("heading", { name: /evidence verification queue/i })).toBeVisible();

  // Filter to Pending verification items so we pick our fresh processed clip reliably
  await page.getByLabel(/filter by status/i).selectOption("PENDING_VERIFICATION");
  await expect(
    page.locator("ul").getByText(/^pending verification$/i).first(),
  ).toBeVisible({ timeout: 60_000 });

  const reviewLink = page.locator("ul").getByRole("link", { name: /review & verify/i }).first();
  await expect(reviewLink).toBeVisible({ timeout: 30_000 });

  await reviewLink.click();

  // Verification player loaded with HTML5 video player
  await expect(page.locator("video")).toBeVisible({ timeout: 20_000 });

  // Add a timestamped segment tag while PENDING_VERIFICATION
  const startInput = page.getByLabel(/start \(sec\)/i);
  const endInput = page.getByLabel(/end \(sec\)/i);
  await startInput.fill("0");
  await endInput.fill("2");
  await page.getByLabel(/note \/ label/i).fill("E2E Stitch Demonstration");
  await page.getByRole("button", { name: /add tag/i }).click();

  await expect(page.getByText("E2E Stitch Demonstration")).toBeVisible();

  // Select neutral VERIFIED option ("Accepted as evidence for this criterion") & record
  await page.getByRole("radio", { name: /accepted as evidence for this criterion/i }).check();
  await page.getByLabel(/assessor comment/i).fill("Verified via E2E flow");
  await page.getByRole("button", { name: /record decision/i }).click();

  await expect(page.getByText(/read-only after decision/i)).toBeVisible();
  await expect(page.getByText(/accepted as evidence for this criterion/i).first()).toBeVisible();

  // Return to Practical Checklist via React Router link and verify criterion count updated
  await page.getByRole("link", { name: /back to practical checklist/i }).click();
  await expect(page.getByText(/verified coverage:/i)).toBeVisible();
  await expect(page.getByText(/verified\)/i).first()).toBeVisible();
});
