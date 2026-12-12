import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { BrowserContext, expect, Page, test } from "@playwright/test";

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");

function runBackendPy(script: string): string {
  return execSync("docker compose exec -T backend python -", {
    cwd: REPO_ROOT,
    input: script,
    encoding: "utf-8",
  }).trim();
}

async function dismissToasts(page: Page): Promise<void> {
  const closeToastBtn = page.getByRole("button", { name: /close notification/i });
  while ((await closeToastBtn.count()) > 0) {
    await closeToastBtn.first().click();
  }
}

function setupReportApprovalE2E(): { assignmentId: number } {
  const out = runBackendPy(`
from datetime import datetime, UTC
from decimal import Decimal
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
from app.modules.assessments.models import (
    AssessmentAssignment, AssessmentTask, AssessmentResult, AssessorObservation
)
from app.modules.skillgap.models import SkillGapRun, SkillGapResult
from app.modules.reports.models import (
    AwardingReviewerAssignment, AssessmentReport, ReportDecision, VerificationToken
)

seed_dev_accounts()
_bootstrap_dev_in_progress_assignment('assessor@skillbridge.local')

with SessionLocal() as db:
    assessor_u = db.scalar(select(User).where(User.email == 'assessor@skillbridge.local'))
    assessor_p = db.scalar(select(AssessorProfile).where(AssessorProfile.user_id == assessor_u.id))
    admin_u = db.scalar(select(User).where(User.email == 'admin@skillbridge.local'))

    rev_role = AuthRepository(db).ensure_role('AWARDING_REVIEWER')
    rev_u = db.scalar(select(User).where(User.email == 'reviewer_e2e@skillbridge.local'))
    if rev_u is None:
        rev_u = User(
            name='Meera Awarding Reviewer',
            email='reviewer_e2e@skillbridge.local',
            mobile='9888877777',
            password_hash=hash_password('ReviewerDevPassword!2026'),
            role_id=rev_role.id,
            role_obj=rev_role,
            status='ACTIVE',
            language='en',
            otp_verified=True,
            mfa_enabled=False,
        )
        db.add(rev_u)
        db.flush()

    worker_role = AuthRepository(db).ensure_role('WORKER')
    worker_u = db.scalar(select(User).where(User.email == 'e2e_p23_worker@skillbridge.local'))
    if worker_u is None:
        worker_u = User(
            name='Anitha P23 Worker',
            email='e2e_p23_worker@skillbridge.local',
            mobile='9777766666',
            password_hash=hash_password('WorkerDevPassword!2026'),
            role_id=worker_role.id,
            role_obj=worker_role,
            status='ACTIVE',
            language='en',
            otp_verified=True,
        )
        db.add(worker_u)
        db.flush()

    wp = db.scalar(select(WorkerProfile).where(WorkerProfile.user_id == worker_u.id))
    if wp is None:
        wp = WorkerProfile(user_id=worker_u.id, trade='Tailoring', preferred_language='en')
        db.add(wp)
        db.flush()

    # Cleanup previous P23 E2E assignments cleanly
    old_assns = list(db.scalars(select(AssessmentAssignment).where(AssessmentAssignment.worker_id == wp.id)).all())
    for old in old_assns:
        rep_ids = list(db.scalars(select(AssessmentReport.id).where(AssessmentReport.assignment_id == old.id)).all())
        if rep_ids:
            db.execute(delete(VerificationToken).where(VerificationToken.report_id.in_(rep_ids)))
        db.execute(delete(ReportDecision).where(ReportDecision.assignment_id == old.id))
        db.execute(delete(AssessmentReport).where(AssessmentReport.assignment_id == old.id))
        db.execute(delete(AwardingReviewerAssignment).where(AwardingReviewerAssignment.assignment_id == old.id))
        db.execute(delete(SkillGapResult).where(SkillGapResult.run_id.in_(
            select(SkillGapRun.id).where(SkillGapRun.assignment_id == old.id)
        )))
        db.execute(delete(SkillGapRun).where(SkillGapRun.assignment_id == old.id))
        db.execute(delete(AssessmentResult).where(AssessmentResult.assignment_id == old.id))
        db.execute(delete(AssessorObservation).where(AssessorObservation.assignment_id == old.id))
        db.execute(delete(AssessmentTask).where(AssessmentTask.assignment_id == old.id))
        db.delete(old)
    db.flush()

    qual = QualificationRepository(db).get_qualification_by_code('QP-ILLUSTRATIVE-001')
    ver = db.scalar(select(QualificationVersion).where(QualificationVersion.qualification_id == qual.id, QualificationVersion.is_active.is_(True)))
    now = datetime.now(UTC)

    assn = AssessmentAssignment(
        worker_id=wp.id,
        assessor_id=assessor_p.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        mode='HYBRID',
        scheduled_at=now,
        duration_minutes=90,
        status='GAP_ANALYSIS_DONE',
        started_at=now,
        submitted_at=now,
        created_by=admin_u.id,
    )
    db.add(assn)
    db.flush()

    nos_rows = list(db.scalars(select(QualificationNOS).where(QualificationNOS.version_id == ver.id).order_by(QualificationNOS.sort_order.asc())).all())
    first_task = None
    for idx, nos in enumerate(nos_rows, start=1):
        t = AssessmentTask(assignment_id=assn.id, nos_id=nos.id, nos_code=nos.nos_code, title=nos.title, sort_order=idx)
        db.add(t)
        if first_task is None:
            first_task = t
    db.flush()
    crit = sorted(nos_rows[0].criteria, key=lambda c: (c.sort_order, c.id))[0]

    db.add(AssessmentResult(
        assignment_id=assn.id,
        task_id=first_task.id,
        criterion_id=crit.id,
        score=Decimal(str(crit.required_level or crit.max_score or '3.00')) if crit.scoring_type == 'NUMERIC' else None,
        outcome='PASS' if crit.scoring_type != 'NUMERIC' else None,
        version=1,
        entered_by=assessor_u.id,
    ))
    db.add(AssessorObservation(
        assignment_id=assn.id,
        task_id=first_task.id,
        criterion_id=crit.id,
        author_id=assessor_u.id,
        text='E2E verified practical garment demonstration.',
    ))

    gap_run = SkillGapRun(
        assignment_id=assn.id,
        worker_id=wp.id,
        qualification_id=qual.id,
        qualification_version_id=ver.id,
        run_number=1,
        engine_version='p18-v1',
        input_fingerprint='e' * 64,
        status='APPROVED',
        total_criteria=1,
        demonstrated_count=1,
        partially_demonstrated_count=0,
        gap_identified_count=0,
        pending_verification_count=0,
        data_quality_warning_count=0,
        generated_by=assessor_u.id,
        acknowledge_pending=False,
        approval_comment='E2E gap run approved.',
        approved_by=assessor_u.id,
        approved_at=now,
    )
    db.add(gap_run)
    db.flush()

    db.add(SkillGapResult(
        run_id=gap_run.id,
        assignment_id=assn.id,
        criterion_id=crit.id,
        nos_id=nos_rows[0].id,
        status='DEMONSTRATED',
        is_mandatory=crit.mandatory,
        is_safety_critical=crit.safety_critical,
        explanation='Practically demonstrated during assessment.',
        worker_reason_code='PRACTICAL_DEMONSTRATION_MET',
        sort_order=1,
    ))

    db.add(AwardingReviewerAssignment(
        assignment_id=assn.id,
        reviewer_user_id=rev_u.id,
        assigned_by=admin_u.id,
        active=True,
    ))
    db.commit()
    print(str(assn.id))
`);
  const last = out.split(/\r?\n/).pop() ?? "";
  const id = Number(last);
  if (!id) throw new Error(`Failed seeding P23 E2E fixture: ${out}`);
  return { assignmentId: id };
}

function extractVerifyTokenFromFinalPdf(assignmentId: number): string {
  const out = runBackendPy(`
import io, re, time
from pypdf import PdfReader
from sqlalchemy import text
from app.core.storage import get_object_storage
from app.db.session import SessionLocal

key = None
for _ in range(30):
    with SessionLocal() as db:
        key = db.execute(
            text(
                "SELECT worker_pdf_storage_key FROM assessment_reports "
                "WHERE assignment_id = :aid AND status = 'FINAL' "
                "ORDER BY id DESC LIMIT 1"
            ),
            {"aid": ${assignmentId}},
        ).scalar()
    if key:
        break
    time.sleep(0.5)

assert key is not None, f"Missing finalized worker PDF for assignment ${assignmentId}"
raw = get_object_storage().download_bytes(str(key))
txt = "\\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(raw)).pages)
m = re.search(r"/verify/([A-Za-z0-9_-]+)", txt)
assert m is not None, f"QR verify URL not found in worker PDF: {txt[:300]}"
print(m.group(1))
`);
  return (out.split(/\r?\n/).pop() ?? "").trim();
}

test.describe("P23 Reports & Approval Workflow E2E", () => {
  test("assessor submits report, awarding reviewer decides, worker sees neutral outcome, public verify shows minimal data", async ({
    browser,
  }) => {
    test.setTimeout(150_000);
    const { assignmentId } = setupReportApprovalE2E();

    // 1. Assessor generates PDF, acknowledges, and submits
    const assessorCtx: BrowserContext = await browser.newContext();
    const assessorPage = await assessorCtx.newPage();
    try {
      await assessorPage.goto("/login");
      await assessorPage.getByLabel(/mobile number or email/i).fill("assessor@skillbridge.local");
      await assessorPage.getByLabel(/^password/i).fill("AssessorDevPassword!2026");
      await assessorPage.getByRole("button", { name: /sign in/i }).click();
      await expect(assessorPage.getByRole("heading", { name: /quick actions/i })).toBeVisible({
        timeout: 20_000,
      });

      await assessorPage.locator('a[href="/assessor/candidates"]').first().click();
      await expect(assessorPage).toHaveURL(/\/assessor\/candidates/);
      await assessorPage.locator('input[type="search"]').fill("Anitha P23 Worker");
      const repLink = assessorPage.locator(
        `a[href="/assessor/candidates/${assignmentId}/reports"]`,
      );
      await expect(repLink).toBeVisible({ timeout: 20_000 });
      await repLink.click();
      await expect(assessorPage).toHaveURL(
        new RegExp(`/assessor/candidates/${assignmentId}/reports`),
      );
      await expect(
        assessorPage.getByText(/This report supports the official decision/i),
      ).toBeVisible({ timeout: 20_000 });
      await assessorPage.getByRole("button", { name: /Generate Report Snapshot/i }).click();
      await expect(assessorPage.getByText("PDF: READY")).toBeVisible({ timeout: 45_000 });

      await dismissToasts(assessorPage);
      await assessorPage.getByRole("checkbox").check();
      await assessorPage.getByRole("button", { name: /Acknowledge & Submit Report/i }).click();
      await expect(assessorPage.getByText("SUBMITTED", { exact: true }).first()).toBeVisible({
        timeout: 20_000,
      });
    } finally {
      await assessorCtx.close();
    }

    // 2. Awarding reviewer reviews report, checks live worker preview, and approves
    const reviewerCtx: BrowserContext = await browser.newContext();
    const reviewerPage = await reviewerCtx.newPage();
    try {
      await reviewerPage.goto("/login");
      await reviewerPage.getByLabel(/mobile number or email/i).fill("reviewer_e2e@skillbridge.local");
      await reviewerPage.getByLabel(/^password/i).fill("ReviewerDevPassword!2026");
      await reviewerPage.getByRole("button", { name: /sign in/i }).click();
      await expect(reviewerPage).toHaveURL(/\/reviewer/);

      await expect(reviewerPage.getByText(/Anitha P23 Worker/i)).toBeVisible({ timeout: 20_000 });
      await reviewerPage.getByRole("link", { name: /Review & Record Decision/i }).first().click();

      await expect(reviewerPage.getByText(/Conflict-of-interest rule/i)).toBeVisible();
      await reviewerPage
        .getByLabel(/Internal Reviewer Comment/i)
        .fill("SECRET_INTERNAL_REVIEWER_NOTE_E2E");
      await reviewerPage
        .getByLabel(/Message for Worker/i)
        .fill("Consistent garment stitching demonstrated cleanly.");

      await expect(reviewerPage.getByText("Exact Worker View Preview")).toBeVisible();
      await reviewerPage.getByRole("button", { name: /Review & Confirm Decision/i }).click();
      await reviewerPage.getByRole("button", { name: /Record Final Decision/i }).click();
      await expect(reviewerPage.getByText("FINAL", { exact: true }).first()).toBeVisible({
        timeout: 25_000,
      });
    } finally {
      await reviewerCtx.close();
    }

    // 3. Worker logs in and sees neutral outcome + worker message (NEVER internal note)
    const workerCtx: BrowserContext = await browser.newContext();
    const workerPage = await workerCtx.newPage();
    try {
      await workerPage.goto("/login");
      await workerPage.getByLabel(/mobile number or email/i).fill("e2e_p23_worker@skillbridge.local");
      await workerPage.getByLabel(/^password/i).fill("WorkerDevPassword!2026");
      await workerPage.getByRole("button", { name: /sign in/i }).click();
      await expect(workerPage).toHaveURL(/\/worker/);

      await workerPage.locator('a[href="/worker/reports"]').first().click();
      await expect(
        workerPage.getByText(/Your assessor and the awarding body have recorded: Approved/i),
      ).toBeVisible({ timeout: 30_000 });
      await expect(
        workerPage.getByText("Consistent garment stitching demonstrated cleanly."),
      ).toBeVisible();
      await expect(
        workerPage.getByRole("button", { name: /Download Worker-Safe PDF/i }),
      ).toBeVisible({ timeout: 15_000 });
      const bodyText = await workerPage.locator("body").innerText();
      expect(bodyText).not.toContain("SECRET_INTERNAL_REVIEWER_NOTE_E2E");
    } finally {
      await workerCtx.close();
    }

    // 4. Unauthenticated public verify page shows minimal metadata & NO personal names
    const verifyToken = extractVerifyTokenFromFinalPdf(assignmentId);
    const publicCtx: BrowserContext = await browser.newContext();
    const publicPage = await publicCtx.newPage();
    try {
      await publicPage.goto(`/verify/${verifyToken}`);
      await expect(publicPage.getByText(/Verified Assessment Report Record/i)).toBeVisible({
        timeout: 20_000,
      });
      await expect(
        publicPage.getByText(/This report supports the official decision/i).first(),
      ).toBeVisible();
      const publicText = await publicPage.locator("body").innerText();
      expect(publicText).not.toContain("Anitha P23 Worker");
      expect(publicText).not.toContain("SECRET_INTERNAL_REVIEWER_NOTE_E2E");
    } finally {
      await publicCtx.close();
    }
  });
});
