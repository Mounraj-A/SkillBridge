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
 * Uses Chromium's fake camera & microphone flags and keeps tokens strictly in memory
 * (no full page reload mid-flow; navigation happens via React Router links).
 */
test.use({
  permissions: ["camera", "microphone"],
  launchOptions: {
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
      "--use-gl=angle",
      "--use-angle=swiftshader",
    ],
  },
});

test.beforeAll(() => {
  const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
  execSync(
    'docker compose exec -T backend python -c "from scripts.upload_demo import _bootstrap_dev_in_progress_assignment; _bootstrap_dev_in_progress_assignment(\'assessor@skillbridge.local\')"',
    { cwd: repoRoot, stdio: "inherit" },
  );
});

test("seeded assessor logs in, opens checklist criterion capture, records short clip, uploads, and reaches Pending verification", async ({
  page,
}) => {
  test.setTimeout(90_000);

  await page.goto("/login");
  await page.getByLabel(/mobile number or email/i).fill("assessor@skillbridge.local");
  await page.getByLabel(/^password/i).fill("AssessorDevPassword!2026");
  await page.getByRole("button", { name: /sign in/i }).click();

  await expect(page.getByRole("heading", { name: /welcome, assessor/i })).toBeVisible();

  // Navigate to Practical Checklist via Primary navigation (no reload)
  await page
    .getByRole("complementary", { name: /primary navigation/i })
    .getByRole("link", { name: /practical checklist/i })
    .click();

  await expect(page.getByTestId("evidence-completeness-meter")).toBeVisible();

  // Open Capture Evidence for the first criterion
  await page.getByRole("link", { name: /capture evidence/i }).first().click();

  await expect(page.getByRole("heading", { name: /practical evidence capture/i })).toBeVisible();
  await expect(page.getByText(/media consent granted/i).first()).toBeVisible();

  // Start camera with Chromium fake device, record a short clip (~2.5s), stop, and queue upload
  await page.getByRole("button", { name: /open camera/i }).click();
  const startRecordBtn = page.getByRole("button", { name: /start recording/i });
  await expect(startRecordBtn).toBeVisible();
  await startRecordBtn.click();

  await expect(page.getByTestId("recording-timer")).toBeVisible();
  await page.waitForTimeout(3500);
  await page.getByRole("button", { name: /^stop$/i }).click();

  const saveQueueBtn = page.getByRole("button", { name: /save to upload queue/i });
  await expect(saveQueueBtn).toBeVisible();
  await saveQueueBtn.click();

  // Navigate to Upload Queue via React Router link and wait for SSE/worker Pending verification
  await page
    .getByRole("complementary", { name: /primary navigation/i })
    .getByRole("link", { name: /upload queue/i })
    .click();

  await expect(page.getByRole("heading", { name: /evidence upload queue/i })).toBeVisible();
  await expect(page.getByText(/^pending verification$/i).first()).toBeVisible({
    timeout: 60_000,
  });
});
