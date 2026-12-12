import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { BrowserContext, expect, Page, test } from "@playwright/test";

async function dismissToasts(page: Page): Promise<void> {
  const closeToastBtn = page.getByRole("button", { name: /close notification/i });
  while ((await closeToastBtn.count()) > 0) {
    await closeToastBtn.first().click();
  }
}

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");

function runBackendPy(script: string): string {
  return execSync("docker compose exec -T backend python -", {
    cwd: REPO_ROOT,
    input: script,
    encoding: "utf-8",
  }).trim();
}

function setupCleanAssignmentForE2E(suffix: string): {
  assignmentId: number;
  criterionId: number;
} {
  const out = runBackendPy(`
from datetime import datetime, UTC
from sqlalchemy import delete, select
from scripts.upload_demo import _bootstrap_dev_in_progress_assignment
from scripts.seed_auth import seed_dev_accounts
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.modules.auth.repository import AuthRepository
from app.modules.users.models import User
from app.modules.workers.models import WorkerProfile
from app.modules.assessors.models import AssessorProfile
from app.modules.qualifications.models import QualificationVersion, QualificationNOS
from app.modules.qualifications.repository import QualificationRepository
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask, AssessmentResult, AssessorObservation
from app.modules.sync.models import SyncBatch, SyncConflict, SyncOperation

seed_dev_accounts()
_bootstrap_dev_in_progress_assignment('assessor@skillbridge.local')

with SessionLocal() as db:
    assessor_u = db.scalar(select(User).where(User.email == 'assessor@skillbridge.local'))
    assessor_p = db.scalar(select(AssessorProfile).where(AssessorProfile.user_id == assessor_u.id))
    admin_u = db.scalar(select(User).where(User.email == 'admin@skillbridge.local'))
    qual = QualificationRepository(db).get_qualification_by_code('QP-ILLUSTRATIVE-001')
    ver = db.scalar(select(QualificationVersion).where(QualificationVersion.qualification_id == qual.id, QualificationVersion.is_active.is_(True)))

    email = f'e2e_${suffix}@skillbridge.local'
    u = db.scalar(select(User).where(User.email == email))
    if u is None:
        role_w = AuthRepository(db).ensure_role('WORKER')
        mobile = '99' + str(abs(hash(email)))[:8].ljust(8, '0')
        u = User(
            name=f'E2E Worker ${suffix}',
            email=email,
            mobile=mobile,
            password_hash=hash_password('WorkerDevPassword!2026'),
            role_id=role_w.id,
            role_obj=role_w,
            status='ACTIVE',
            language='en',
            otp_verified=True,
        )
        db.add(u)
        db.flush()
    wp = db.scalar(select(WorkerProfile).where(WorkerProfile.user_id == u.id))
    if wp is None:
        wp = WorkerProfile(user_id=u.id, preferred_language='en')
        db.add(wp)
        db.flush()

    # Clean previous non-terminal assignments & conflicts for THIS test's worker if left over from prior runs
    e2e_users = list(db.scalars(select(User).where(User.email.in_(['e2e_sync_a@skillbridge.local', 'e2e_cancel_b@skillbridge.local', 'e2e_two_dev_a@skillbridge.local']))).all())
    e2e_user_ids = [eu.id for eu in e2e_users]
    old_wps = list(db.scalars(select(WorkerProfile).where(WorkerProfile.user_id.in_(e2e_user_ids))).all()) if e2e_user_ids else []
    old_wp_ids = [ow.id for ow in old_wps]
    old_assns = list(db.scalars(select(AssessmentAssignment).where(AssessmentAssignment.worker_id.in_(old_wp_ids))).all()) if old_wp_ids else []
    for old in old_assns:
        db.execute(delete(SyncConflict).where(SyncConflict.assignment_id == old.id))
        db.execute(delete(SyncOperation).where(SyncOperation.assignment_id == old.id))
        db.execute(delete(SyncBatch).where(SyncBatch.assignment_id == old.id))
        db.execute(delete(AssessmentResult).where(AssessmentResult.assignment_id == old.id))
        db.execute(delete(AssessorObservation).where(AssessorObservation.assignment_id == old.id))
        db.execute(delete(AssessmentTask).where(AssessmentTask.assignment_id == old.id))
        db.delete(old)
    db.flush()

    now = datetime.now(UTC)
    assn = AssessmentAssignment(
        worker_id=wp.id,
        assessor_id=assessor_p.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode='OFFLINE',
        scheduled_at=now,
        duration_minutes=90,
        status='IN_PROGRESS',
        started_at=now,
        created_by=admin_u.id,
    )
    db.add(assn)
    db.flush()

    nos_rows = list(db.scalars(select(QualificationNOS).where(QualificationNOS.version_id == ver.id).order_by(QualificationNOS.sort_order.asc())).all())
    for idx, nos in enumerate(nos_rows, start=1):
        db.add(AssessmentTask(assignment_id=assn.id, nos_id=nos.id, nos_code=nos.nos_code, title=nos.title, sort_order=idx))
    crit = sorted(nos_rows[0].criteria, key=lambda c: (c.sort_order, c.id))[0]
    db.commit()
    print(f'{assn.id},{crit.id}')
`);
  const lastLine = out.split(/\r?\n/).pop() ?? "";
  const [aid, cid] = lastLine.split(",").map(Number);
  if (!aid || !cid) {
    throw new Error(`Failed to provision assignment: ${out}`);
  }
  return { assignmentId: aid, criterionId: cid };
}

async function loginAsAssessorAndPrepareOffline(
  page: Page,
  assignmentId: number,
  pin: string,
): Promise<void> {
  await page.goto("/login");
  await page.getByLabel(/mobile number or email/i).fill("assessor@skillbridge.local");
  await page.getByLabel(/^password/i).fill("AssessorDevPassword!2026");
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page.getByRole("heading", { name: /quick actions/i })).toBeVisible({
    timeout: 20_000,
  });

  await page.locator('a[href="/assessor/offline"]').first().click();
  await expect(page).toHaveURL(/\/assessor\/offline/);
  await expect(page.locator("#vault-setup-pass")).toBeVisible({ timeout: 20_000 });
  await page.locator("#vault-setup-pass").fill(pin);
  await page.locator("#vault-setup-confirm").fill(pin);
  await page.getByRole("button", { name: /set passphrase/i }).click();

  const prepRow = page.getByTestId(`prepare-row-${assignmentId}`);
  await expect(prepRow).toBeVisible({ timeout: 20_000 });
  await dismissToasts(page);
  await prepRow.getByRole("button", { name: /download for offline|re-download/i }).click();
  await expect(page.getByTestId(`offline-pkg-card-${assignmentId}`)).toBeVisible({
    timeout: 20_000,
  });
}

async function scoreFirstCriterionOffline(
  page: Page,
  assignmentId: number,
  criterionId: number,
  choiceIndex: number,
  noteText: string,
): Promise<void> {
  await page.getByTestId(`offline-pkg-card-${assignmentId}`).getByRole("button", { name: /open encrypted package/i }).click();
  const scorer = page.getByTestId("offline-package-scorer");
  await expect(scorer).toBeVisible();

  const card = scorer.getByTestId(`offline-criterion-${criterionId}`);
  await expect(card).toBeVisible();
  const rubricBtns = card.locator("button:not([data-testid^='offline-save-'])").filter({ hasNotText: /attach/i });
  if ((await rubricBtns.count()) > choiceIndex) {
    await rubricBtns.nth(choiceIndex).click();
  } else {
    const numInput = card.locator("input[type='number']");
    if ((await numInput.count()) > 0) {
      await numInput.fill(String(choiceIndex + 1));
    }
  }
  await card.locator(`#offline-obs-${criterionId}`).fill(noteText);
  await card.getByTestId(`offline-save-${criterionId}`).click();
  await expect(card).toContainText(/local draft \(pending\)|saved locally/i, { timeout: 10_000 });
}

test.describe("P22 Sync & Conflict Handling E2E", () => {
  test("Scenario A: two offline devices edit the same criterion; Device A syncs first, Device B gets conflict and resolves with APPLY_LOCAL_AS_NEW", async ({
    browser,
  }) => {
    test.setTimeout(150_000);
    const { assignmentId, criterionId } = setupCleanAssignmentForE2E("two_dev_a");

    const ctxA: BrowserContext = await browser.newContext();
    const ctxB: BrowserContext = await browser.newContext();
    const pageA = await ctxA.newPage();
    const pageB = await ctxB.newPage();

    try {
      // Both devices prepare while online (holding identical base_version)
      await loginAsAssessorAndPrepareOffline(pageA, assignmentId, "DeviceAPin!2026");
      await loginAsAssessorAndPrepareOffline(pageB, assignmentId, "DeviceBPin!2026");

      // Both go offline & score the same criterion differently
      await ctxA.setOffline(true);
      await ctxB.setOffline(true);
      await scoreFirstCriterionOffline(
        pageA,
        assignmentId,
        criterionId,
        0,
        "Device A observation note",
      );
      await scoreFirstCriterionOffline(
        pageB,
        assignmentId,
        criterionId,
        1,
        "Device B observation note",
      );

      // Device A comes online and navigates via SPA link (keeps in-memory JWT & DEK)
      await ctxA.setOffline(false);
      await pageA.locator('a[href="/assessor/sync"]').first().click();
      await expect(pageA).toHaveURL(/\/assessor\/sync/);
      const allSavedA = pageA.getByTestId("all-changes-saved-badge");
      const syncBtnA = pageA.getByTestId("sync-now-btn");
      if ((await allSavedA.count()) === 0 && (await syncBtnA.isEnabled())) {
        await syncBtnA.click();
      }
      await expect(allSavedA).toBeVisible({
        timeout: 20_000,
      });

      // Device B comes online and syncs -> triggers conflict
      await ctxB.setOffline(false);
      await pageB.locator('a[href="/assessor/sync"]').first().click();
      await expect(pageB).toHaveURL(/\/assessor\/sync/);
      const conflictStat = pageB.getByTestId("sync-stat-conflicts");
      const syncBtnB = pageB.getByTestId("sync-now-btn");
      if ((await conflictStat.textContent()) !== "1" && (await syncBtnB.isEnabled())) {
        await syncBtnB.click();
      }
      await expect(conflictStat).toHaveText("1", { timeout: 20_000 });
      const firstConflictCard = pageB.locator("[data-testid^='conflict-card-']").first();
      await expect(firstConflictCard).toBeVisible();
      await expect(firstConflictCard).toContainText(/VERSION_MISMATCH|ASSIGNMENT/i);
      await expect(firstConflictCard).toContainText(/Device A observation note/);
      await expect(firstConflictCard).toContainText(/Device B observation note/);

      // Resolve with APPLY_LOCAL_AS_NEW + note
      await dismissToasts(pageB);
      await firstConflictCard.locator("[data-testid^='conflict-note-input-']").fill("Verified Device B reading on site");
      await firstConflictCard.locator("[data-testid^='resolve-apply-new-']").click();

      await expect(conflictStat).toHaveText("0", { timeout: 20_000 });
      await expect(pageB.getByTestId("all-changes-saved-badge")).toBeVisible({
        timeout: 20_000,
      });

      // Verify server DB reflects Device B's observation + audit trail chain
      const verifiedDb = runBackendPy(`
from app.main import app as _app  # noqa: F401
from sqlalchemy import select
from app.db.session import SessionLocal
from app.modules.assessments.models import AssessmentResult
from app.modules.audit.models import AuditLog

with SessionLocal() as db:
    r = db.scalar(select(AssessmentResult).where(AssessmentResult.assignment_id == ${assignmentId}, AssessmentResult.criterion_id == ${criterionId}))
    logs = list(db.scalars(select(AuditLog).where(AuditLog.action == 'SYNC_CONFLICT_RESOLVED').order_by(AuditLog.id.desc())).all())
    assert r is not None and r.observation == 'Device B observation note', f'obs={r and r.observation}'
    assert r.version >= 2
    assert any(l.new_value and 'original_client_id' in l.new_value and 'new_client_id' in l.new_value for l in logs)
    print('OK')
`);
      expect(verifiedDb).toBe("OK");
    } finally {
      await ctxA.close();
      await ctxB.close();
      runBackendPy(`
from app.main import app as _app  # noqa: F401
from sqlalchemy import delete
from app.db.session import SessionLocal
from app.modules.assessments.models import AssessmentAssignment, AssessmentTask, AssessmentResult, AssessorObservation
from app.modules.sync.models import SyncBatch, SyncConflict, SyncOperation

with SessionLocal() as db:
    db.execute(delete(SyncConflict).where(SyncConflict.assignment_id == ${assignmentId}))
    db.execute(delete(SyncOperation).where(SyncOperation.assignment_id == ${assignmentId}))
    db.execute(delete(SyncBatch).where(SyncBatch.assignment_id == ${assignmentId}))
    db.execute(delete(AssessmentResult).where(AssessmentResult.assignment_id == ${assignmentId}))
    db.execute(delete(AssessorObservation).where(AssessorObservation.assignment_id == ${assignmentId}))
    db.execute(delete(AssessmentTask).where(AssessmentTask.assignment_id == ${assignmentId}))
    db.execute(delete(AssessmentAssignment).where(AssessmentAssignment.id == ${assignmentId}))
    db.commit()
`);
    }
  });

  test("Scenario B: admin cancels assignment while assessor is offline -> sync raises conflict and preserves local data until resolved", async ({
    browser,
  }) => {
    test.setTimeout(150_000);
    const { assignmentId, criterionId } = setupCleanAssignmentForE2E("cancel_b");

    const ctx: BrowserContext = await browser.newContext();
    const page = await ctx.newPage();

    try {
      await loginAsAssessorAndPrepareOffline(page, assignmentId, "CancelPin!2026");

      // Go offline, score criterion AND save standalone observation note
      await ctx.setOffline(true);
      await scoreFirstCriterionOffline(
        page,
        assignmentId,
        criterionId,
        0,
        "Score recorded before cancel notice",
      );
      const scorer = page.getByTestId("offline-package-scorer");
      await scorer.getByLabel(/new offline observation/i).fill("Preserved note on cancelled assignment");
      await dismissToasts(page);
      await scorer.getByRole("button", { name: /save observation offline/i }).click();
      await expect(scorer).toContainText(/Preserved note on cancelled assignment/, { timeout: 10_000 });

      // While assessor is offline, transition the assignment to CANCELLED on the server
      const cancelledFlag = runBackendPy(`
from app.main import app as _app  # noqa: F401
from datetime import datetime, UTC
from sqlalchemy import select
from app.db.session import SessionLocal
from app.modules.assessments.models import AssessmentAssignment

with SessionLocal() as db:
    assn = db.scalar(select(AssessmentAssignment).where(AssessmentAssignment.id == ${assignmentId}))
    assn.status = 'CANCELLED'
    assn.cancelled_at = datetime.now(UTC)
    assn.cancellation_reason = 'Candidate rescheduled due to power outage'
    db.commit()
    print('CANCELLED')
`);
      expect(cancelledFlag).toBe("CANCELLED");

      // Assessor reconnects online & opens Sync Center via SPA navigation
      await ctx.setOffline(false);
      await dismissToasts(page);
      await page.locator('a[href="/assessor/sync"]').first().click();
      await expect(page).toHaveURL(/\/assessor\/sync/);
      const conflictStat = page.getByTestId("sync-stat-conflicts");
      const syncBtnC = page.getByTestId("sync-now-btn");
      await page.waitForTimeout(1000);
      if ((await conflictStat.textContent()) !== "2") {
        await expect(syncBtnC).toBeEnabled({ timeout: 15_000 }).catch(() => undefined);
        if ((await conflictStat.textContent()) !== "2" && (await syncBtnC.isEnabled())) {
          await syncBtnC.click();
        }
      }
      await expect(conflictStat).toHaveText("2", { timeout: 20_000 });
      await expect(page.getByText(/CANCELLED/).first()).toBeVisible();
      await expect(page.getByText(/Preserved note on cancelled assignment/)).toBeVisible();

      // Local encrypted package still readable on device as CANCELLED until resolved/wiped
      await dismissToasts(page);
      await page.locator('a[href="/assessor/offline"]').first().click();
      await expect(page).toHaveURL(/\/assessor\/offline/);
      const pkgCard = page.getByTestId(`offline-pkg-card-${assignmentId}`);
      await expect(pkgCard).toContainText(/CANCELLED/);
      await pkgCard.getByRole("button", { name: /open encrypted package/i }).click();
      await expect(page.getByTestId("offline-package-scorer")).toContainText(
        /Score recorded before cancel notice|Preserved note on cancelled assignment/,
      );

      // Copy & Discard conflicts via Sync Center -> cleans state
      await dismissToasts(page);
      await page.locator('a[href="/assessor/sync"]').first().click();
      await expect(page).toHaveURL(/\/assessor\/sync/);
      const obsCopyBtn = page.locator("[data-testid^='copy-note-']").first();
      await expect(obsCopyBtn).toBeVisible();
      await obsCopyBtn.click();

      await dismissToasts(page);
      while ((await page.locator("[data-testid^='conflict-card-']").count()) > 0) {
        await dismissToasts(page);
        const discardBtn = page.locator("[data-testid^='resolve-discard-']").first();
        await discardBtn.click();
        await page.waitForTimeout(400);
      }
      await expect(conflictStat).toHaveText("0", { timeout: 15_000 });
    } finally {
      await ctx.close();
    }
  });
});
