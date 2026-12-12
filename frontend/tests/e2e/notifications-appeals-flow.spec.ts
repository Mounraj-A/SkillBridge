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

async function dismissToasts(page: Page): Promise<void> {
  const closeToastBtn = page.getByRole("button", { name: /close notification/i });
  while ((await closeToastBtn.count()) > 0) {
    await closeToastBtn.first().click();
  }
}

function setupP24FlowData(): { assignmentId: number; workerEmail: string; reviewerEmail: string } {
  const out = runBackendPy(`
import json
from datetime import datetime, UTC
from decimal import Decimal
from sqlalchemy import delete, select
from scripts.seed_auth import seed_dev_accounts
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.modules.auth.repository import AuthRepository
from app.modules.users.models import User
from app.modules.workers.models import WorkerProfile, Consent
from app.modules.assessors.models import AssessorProfile
from app.modules.qualifications.models import QualificationVersion, QualificationNOS, PerformanceCriterion
from app.core.rate_limit import get_redis_client
from app.modules.assessments.models import (
    AssessmentAssignment, AssessmentTask, AssessmentResult, Notification
)
from app.modules.notifications.models import (
    ChannelPreference, ContactVerification, NotificationDelivery
)
from app.modules.appeals.models import WorkerAppeal, WorkerAppealEvent
from app.modules.reports.models import AssessmentReport, ReportDecision
from app.modules.skillgap.models import SkillGapRun, SkillGapResult
from app.modules.training.models import TrainingPlan, TrainingRecommendation, TrainingModule, TrainingProvider

seed_dev_accounts()

with SessionLocal() as db:
    admin_u = db.scalar(select(User).where(User.email == 'admin@skillbridge.local'))
    assessor_u = db.scalar(select(User).where(User.email == 'assessor@skillbridge.local'))
    assessor_p = db.scalar(select(AssessorProfile).where(AssessorProfile.user_id == assessor_u.id))

    rev_role = AuthRepository(db).ensure_role('AWARDING_REVIEWER')
    rev_u = db.scalar(select(User).where(User.email == 'reviewer_p24_e2e@skillbridge.local'))
    if rev_u is None:
        rev_u = User(
            name='P24 Independent Reviewer',
            email='reviewer_p24_e2e@skillbridge.local',
            mobile='9888877788',
            password_hash=hash_password('ReviewerP24!2026'),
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
    worker_u = db.scalar(select(User).where(User.email.in_(['e2e_p24_worker@example.com', 'e2e_p24_worker@skillbridge.local'])))
    if worker_u is None:
        worker_u = User(
            name='Kavitha P24 Worker',
            email='e2e_p24_worker@example.com',
            mobile='9777766677',
            password_hash=hash_password('WorkerP24!2026'),
            role_id=worker_role.id,
            role_obj=worker_role,
            status='ACTIVE',
            language='en',
            otp_verified=True,
        )
        db.add(worker_u)
        db.flush()
    else:
        worker_u.email = 'e2e_p24_worker@example.com'
        worker_u.email_verified_at = None
    worker_p = db.scalar(select(WorkerProfile).where(WorkerProfile.user_id == worker_u.id))
    if worker_p is None:
        worker_p = WorkerProfile(user_id=worker_u.id, trade='Tailoring', location='Chennai')
        db.add(worker_p)
        db.flush()

    db.execute(delete(ContactVerification).where(ContactVerification.user_id == worker_u.id))
    db.execute(delete(ChannelPreference).where(ChannelPreference.user_id == worker_u.id))
    db.execute(delete(WorkerAppealEvent))
    db.execute(delete(WorkerAppeal).where(WorkerAppeal.worker_id == worker_p.id))
    db.execute(delete(NotificationDelivery).where(
        NotificationDelivery.notification_id.in_(
            select(Notification.id).where(Notification.user_id == worker_u.id)
        )
    ))
    db.execute(delete(Notification).where(Notification.user_id == worker_u.id))

    if not db.scalar(select(Consent).where(Consent.user_id == worker_u.id, Consent.consent_type == 'DATA')):
        db.add(Consent(user_id=worker_u.id, consent_type='DATA', version='1.0', granted=True))
    if not db.scalar(select(Consent).where(Consent.user_id == worker_u.id, Consent.consent_type == 'MEDIA')):
        db.add(Consent(user_id=worker_u.id, consent_type='MEDIA', version='1.0', granted=True))

    qver = db.scalar(select(QualificationVersion).where(QualificationVersion.is_active.is_(True)))
    nos = db.scalar(select(QualificationNOS).where(QualificationNOS.version_id == qver.id))
    crit = db.scalar(select(PerformanceCriterion).where(PerformanceCriterion.nos_id == nos.id))
    now = datetime.now(UTC)

    try:
        rc = get_redis_client()
        for pat in ('ratelimit:contact_verify:*', 'ratelimit:notify_test:*', 'ratelimit:appeal_create:*', 'ratelimit:auth:*'):
            keys = list(rc.scan_iter(match=pat))
            if keys:
                rc.delete(*keys)
    except Exception:
        pass

    assn = db.scalar(select(AssessmentAssignment).where(AssessmentAssignment.worker_id == worker_p.id))
    if assn is None:
        assn = AssessmentAssignment(
            worker_id=worker_p.id,
            assessor_id=assessor_p.id,
            qualification_id=qver.qualification_id,
            qualification_version_id=qver.id,
            mode='OFFLINE',
            venue='Chennai E2E',
            scheduled_at=now,
            started_at=now,
            submitted_at=now,
            duration_minutes=60,
            status='APPROVED',
            created_by=admin_u.id,
        )
        db.add(assn)
        db.flush()
        task = AssessmentTask(assignment_id=assn.id, nos_id=nos.id, nos_code=nos.nos_code, title=nos.title, sort_order=1)
        db.add(task)
        db.flush()
        db.add(AssessmentResult(assignment_id=assn.id, task_id=task.id, criterion_id=crit.id, score=Decimal('2.00'), entered_by=assessor_u.id, version=1))
        gap = SkillGapRun(
            assignment_id=assn.id, worker_id=worker_p.id, qualification_id=qver.qualification_id, qualification_version_id=qver.id,
            run_number=1, status='APPROVED', engine_version='v1', input_fingerprint='e'*64,
            total_criteria=1, demonstrated_count=1, partially_demonstrated_count=0, gap_identified_count=0, pending_verification_count=0,
            generated_by=assessor_u.id, approved_by=assessor_u.id, approved_at=now,
        )
        db.add(gap)
        db.flush()
        rep = AssessmentReport(
            assignment_id=assn.id, version=1,
            reviewer_snapshot={'worker_display_name': worker_u.name},
            worker_snapshot={'worker_display_name': worker_u.name},
            source_ids={'gap_run_id': gap.id},
            content_hash='f'*64, template_version='v1', engine_version='v1',
            status='FINAL', pdf_status='READY',
            pdf_storage_key='e2e/rev.pdf', pdf_sha256='1'*64,
            worker_pdf_storage_key='e2e/wrk.pdf', worker_pdf_sha256='2'*64,
            generated_by=assessor_u.id, generated_at=now, submitted_at=now, submission_acknowledged=True,
        )
        db.add(rep)
        db.flush()
        db.add(ReportDecision(
            report_id=rep.id, assignment_id=assn.id, decision='APPROVED',
            comment='Independent approval', comment_for_worker='Summary ready.',
            decided_by=assessor_u.id, decider_role='AWARDING_REVIEWER', decided_at=now,
        ))
    db.commit()
    print(json.dumps({'assignmentId': assn.id, 'workerEmail': worker_u.email, 'reviewerEmail': rev_u.email}))
`);
  return JSON.parse(out.split("\n").pop() || "{}");
}

test("worker verifies email opt-in, raises appeal after decision, reviewer responds without outcome leak", async ({
  page,
}) => {
  test.setTimeout(180_000);
  const { workerEmail, reviewerEmail } = setupP24FlowData();

  // 1. Worker logs in and navigates via SPA links to Notification Preferences
  await loginAs(page, workerEmail, "WorkerP24!2026");
  await expect(page).toHaveURL(/\/worker/);
  await page.getByRole("button", { name: /Notifications/i }).click();
  await page.getByRole("link", { name: /Notification preferences/i }).click();
  await expect(page).toHaveURL(/\/notifications\/preferences/);

  await page.getByLabel(/Enter email address/i).fill(workerEmail);
  await page.getByRole("button", { name: /Send verification code/i }).click();
  await expect(page.getByText(/Enter 6-digit code/i)).toBeVisible();

  // Replace issued verification code hash deterministically in test DB without touching prod logic
  runBackendPy(`
from sqlalchemy import select
from app.core.security import hash_token
from app.db.session import SessionLocal
from app.modules.notifications.models import ContactVerification
from app.modules.users.models import User
with SessionLocal() as db:
    u = db.scalar(select(User).where(User.email == '${workerEmail}'))
    cv = db.scalar(select(ContactVerification).where(ContactVerification.user_id == u.id).order_by(ContactVerification.id.desc()))
    cv.code_hash = hash_token('777888')
    db.commit()
`);

  await page.getByLabel(/Enter 6-digit code/i).fill("777888");
  await page.getByRole("button", { name: /Confirm verification/i }).click();
  await expect(page.getByText(/Verified/).first()).toBeVisible();
  await dismissToasts(page);

  // Opt into EMAIL and save preferences, then trigger test notification
  const emailCheckbox = page.locator("label", { hasText: "EMAIL" }).locator("input[type='checkbox']");
  if (!(await emailCheckbox.isChecked())) {
    await emailCheckbox.check();
  }
  await page.getByRole("button", { name: /Save preferences/i }).click();
  await dismissToasts(page);
  await page.getByRole("button", { name: /Send test notification/i }).click();

  // Verify in-app notification + external EMAIL delivery row exist cleanly
  await expect
    .poll(() =>
      runBackendPy(`
from sqlalchemy import select
from app.db.session import SessionLocal
from app.modules.workers import models as _wm  # noqa: F401
from app.modules.assessors import models as _am  # noqa: F401
from app.modules.qualifications import models as _qm  # noqa: F401
from app.modules.notifications.models import NotificationDelivery
from app.modules.assessments.models import Notification
from app.modules.users.models import User
with SessionLocal() as db:
    u = db.scalar(select(User).where(User.email == '${workerEmail}'))
    d = db.scalar(
        select(NotificationDelivery)
        .join(Notification, NotificationDelivery.notification_id == Notification.id)
        .where(Notification.user_id == u.id, NotificationDelivery.channel == 'EMAIL')
    )
    print('FOUND' if d is not None else 'MISSING')
`),
    )
    .toBe("FOUND");

  // 2. Worker raises a REPORT_DECISION appeal via SPA navigation
  await page.getByRole("link", { name: /^Appeals$/i }).first().click();
  await expect(page).toHaveURL(/\/worker\/appeals/);
  await page.getByLabel(/Concern details/i).fill(
    "Requesting a human explanation regarding the assessment decision date.",
  );
  await dismissToasts(page);
  await page.getByRole("button", { name: /Submit Appeal/i }).click();
  await expect(page.getByText("Requesting a human explanation regarding the assessment decision date.")).toBeVisible();

  // 3. Log out and sign in as independent Reviewer to answer the appeal
  await page.getByRole("button", { name: /Log out/i }).click();
  await loginAs(page, reviewerEmail, "ReviewerP24!2026");
  await expect(page).toHaveURL(/\/reviewer/);
  await page.getByRole("link", { name: /Appeals Queue/i }).first().click();
  await expect(page).toHaveURL(/\/appeals/);
  await page.getByRole("button", { name: /Manage/i }).first().click();
  await page
    .getByPlaceholder(/Provide a clear, plain-text explanation/i)
    .fill("Independent reviewer verified the official summary date and explanation.");
  await dismissToasts(page);
  await page.getByRole("button", { name: /Send Official Response/i }).click();
  await expect(page.getByText(/Independent reviewer verified the official summary date/)).toBeVisible();

  // 4. Worker signs back in, opens notifications via SPA bell/nav + sees full response on Appeals
  await page.getByRole("button", { name: /Log out/i }).click();
  await loginAs(page, workerEmail, "WorkerP24!2026");
  await expect(page).toHaveURL(/\/worker/);
  await page.getByRole("link", { name: /^Notifications$/i }).first().click();
  await expect(page).toHaveURL(/\/worker\/notifications/);
  await expect(page.locator("main")).toContainText("Appeal response recorded");
  await expect(page.locator("main")).not.toContainText("APPROVED");
  await expect(page.locator("main")).not.toContainText("REJECTED");

  await page.getByRole("link", { name: /^Appeals$/i }).first().click();
  await expect(
    page.getByText(/Independent reviewer verified the official summary date/),
  ).toBeVisible();
});
