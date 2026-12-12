import { expect, test } from "@playwright/test";

/**
 * Prerequisites:
 *   1. Docker stack running (`docker compose up -d`) with `alembic upgrade head`.
 *   2. Dev seed applied (`docker compose exec backend python -m scripts.seed_auth`).
 *
 * NOTE: Tokens are stored in memory only, so this E2E flow logs in once at the start
 * and navigates exclusively via React Router links (no full page reloads mid-flow).
 */
test("seeded worker logs in, grants AI consent, submits experience, extracts and confirms skills", async ({
  page,
}) => {
  await page.goto("/login");

  await page.getByLabel(/mobile number or email/i).fill("lakshmi@skillbridge.local");
  await page.getByLabel(/^password/i).fill("WorkerDevPassword!2026");
  await page.getByRole("button", { name: /sign in/i }).click();

  await expect(page.getByRole("heading", { name: /welcome, lakshmi/i })).toBeVisible();

  // Navigate to Profile & ensure AI consent is granted
  await page
    .getByRole("complementary", { name: /primary navigation/i })
    .getByRole("link", { name: /^profile$/i })
    .click();

  const aiCard = page.getByTestId("consent-card-AI");
  await expect(aiCard).toBeVisible();
  const grantAiBtn = aiCard.getByRole("button", { name: /grant consent/i });
  if (await grantAiBtn.isVisible()) {
    await grantAiBtn.click();
    await expect(aiCard.getByText(/^granted$/i)).toBeVisible();
  }

  // Navigate to Experience and submit a tailoring experience
  await page
    .getByRole("complementary", { name: /primary navigation/i })
    .getByRole("link", { name: /^experience$/i })
    .click();

  await page.getByLabel(/^trade/i).fill("Tailoring (ILLUSTRATIVE)");
  await page.getByLabel(/role \/ job title/i).fill("Self-employed Tailor");
  await page
    .getByLabel(/original description/i)
    .fill(
      "I take body measurements with measuring tape and operate a sewing machine for blouse stitching.",
    );
  await page.getByRole("button", { name: /submit experience/i }).click();

  await expect(page.getByText(/experience saved/i).first()).toBeVisible();

  // Navigate to AI Skills Review via the experience card link
  await page.getByRole("link", { name: /extract skills from this experience/i }).first().click();

  await expect(page.getByText(/declared by you, not yet verified/i)).toBeVisible();
  await page.getByRole("button", { name: /extract skills with ai/i }).click();

  // Wait for AI-proposed skills (loaded from GET /workers/me/skills)
  await expect(page.getByText(/ai suggested \d+ skills/i)).toBeVisible({ timeout: 30_000 });
  const confirmButtons = page.getByRole("button", { name: /^confirm$/i });
  await expect(confirmButtons.first()).toBeVisible();

  await confirmButtons.first().click();
  await page.getByRole("button", { name: /save skill changes/i }).click();

  await expect(page.getByText(/skills updated successfully/i).first()).toBeVisible();
  await expect(page.getByText(/confirmed by you \(not verified\)/i).first()).toBeVisible();
});
