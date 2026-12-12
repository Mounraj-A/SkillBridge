import { Navigate, Route, Routes } from "react-router-dom";

import { SectionPlaceholder } from "../components/RoleDashboardPlaceholder";
import { AuthenticatedRoleShell } from "../components/AuthenticatedRoleShell";
import { PwaStatusBar } from "../pwa/PwaStatusBar";
import {
  ADMIN_NAV_ITEMS,
  ASSESSOR_NAV_ITEMS,
  REVIEWER_NAV_ITEMS,
  WORKER_NAV_ITEMS,
} from "./navItems";
import { AdminAssessmentsPage } from "../features/admin/AdminAssessmentsPage";
import { AdminAssessorsPage } from "../features/admin/AdminAssessorsPage";
import { AdminDashboardPage } from "../features/admin/AdminDashboardPage";
import { AdminEvidencePage } from "../features/admin/AdminEvidencePage";
import { AdminShell } from "../features/admin/AdminShell";
import { AdminTrainingPage } from "../features/admin/training/AdminTrainingPage";
import { AdminUsersPage } from "../features/admin/AdminUsersPage";
import { AdminAssessorQualityPage } from "../features/quality/AdminAssessorQualityPage";
import { AssessorConsistencyPage } from "../features/quality/AssessorConsistencyPage";
import { AdminQualificationDetailPage } from "../features/admin/qualifications/AdminQualificationDetailPage";
import { AdminQualificationImportPage } from "../features/admin/qualifications/AdminQualificationImportPage";
import { AdminQualificationsPage } from "../features/admin/qualifications/AdminQualificationsPage";
import { AssessorCandidateDetailPage } from "../features/assessor/AssessorCandidateDetailPage";
import { AssessorCandidatesPage } from "../features/assessor/AssessorCandidatesPage";
import { AssessorChecklistPage } from "../features/assessor/AssessorChecklistPage";
import { AssessorDashboardPage } from "../features/assessor/AssessorDashboardPage";
import { AssessorQualificationReviewPage } from "../features/assessor/AssessorQualificationReviewPage";
import { AssessorSchedulePage } from "../features/assessor/AssessorSchedulePage";
import { AssessorShell } from "../features/assessor/AssessorShell";
import { AssessorSkillGapReviewPage } from "../features/assessor/AssessorSkillGapReviewPage";
import { AssessorStartAssessmentPage } from "../features/assessor/AssessorStartAssessmentPage";
import { AssessorTrainingEnrolmentsPage } from "../features/assessor/AssessorTrainingEnrolmentsPage";
import { AssessorTrainingReviewPage } from "../features/assessor/AssessorTrainingReviewPage";
import { EvidenceCapturePage } from "../features/evidence/EvidenceCapturePage";
import { EvidenceVerificationPlayerPage } from "../features/evidence/EvidenceVerificationPlayerPage";
import { EvidenceVerifyListPage } from "../features/evidence/EvidenceVerifyListPage";
import { UploadQueuePage } from "../features/evidence/UploadQueuePage";
import { ForgotResetPasswordPage } from "../features/auth/ForgotResetPasswordPage";
import { OfflineAssessmentsPage } from "../features/offline/OfflineAssessmentsPage";
import { OfflineFallbackPage } from "../features/offline/OfflineFallbackPage";
import { OfflineSyncPage } from "../features/offline/OfflineSyncPage";
import { LoginPage } from "../features/auth/LoginPage";
import { RegisterPage } from "../features/auth/RegisterPage";
import { RoleGuard } from "../features/auth/RoleGuard";
import { roleHomePath, useAuthStore } from "../features/auth/store";
import { WorkerAssessmentsPage } from "../features/worker/WorkerAssessmentsPage";
import { WorkerDashboardPage } from "../features/worker/WorkerDashboardPage";
import { WorkerExperiencePage } from "../features/worker/WorkerExperiencePage";
import { WorkerProfilePage } from "../features/worker/WorkerProfilePage";
import { WorkerQualificationsPage } from "../features/worker/WorkerQualificationsPage";
import { WorkerReportsPage } from "../features/reports/WorkerReportsPage";
import { WorkerShell } from "../features/worker/WorkerShell";
import { WorkerSkillGapsPage } from "../features/worker/WorkerSkillGapsPage";
import { WorkerSkillsPage } from "../features/worker/WorkerSkillsPage";
import { WorkerTrainingPage } from "../features/worker/WorkerTrainingPage";
import { AdminReportsPage } from "../features/reports/AdminReportsPage";
import { AdminNotificationsPage } from "../features/notifications/AdminNotificationsPage";
import { NotificationsPage } from "../features/notifications/NotificationsPage";
import { NotificationSettingsPage } from "../features/notifications/NotificationSettingsPage";
import { AppealsQueuePage } from "../features/appeals/AppealsQueuePage";
import { WorkerAppealsPage } from "../features/appeals/WorkerAppealsPage";
import { HelpCentrePage } from "../features/help/HelpCentrePage";
import { AssessorReportPage } from "../features/reports/AssessorReportPage";
import { PublicVerifyPage } from "../features/reports/PublicVerifyPage";
import { ReviewerDecisionPage } from "../features/reports/ReviewerDecisionPage";
import { ReviewerQueuePage } from "../features/reports/ReviewerQueuePage";
import { ReviewerShell } from "../features/reports/ReviewerShell";
import { AdminAIMonitoringPage } from "../features/governance/AdminAIMonitoringPage";
import { AdminAnalyticsPage } from "../features/governance/AdminAnalyticsPage";
import { AdminAuditPage } from "../features/governance/AdminAuditPage";
import { AdminCorrectionsPage } from "../features/governance/AdminCorrectionsPage";
import { AdminRetentionPage } from "../features/governance/AdminRetentionPage";
import { AdminSettingsPage } from "../features/governance/AdminSettingsPage";

function RootRedirect() {
  const { accessToken, user } = useAuthStore();
  if (accessToken && user) {
    return <Navigate to={roleHomePath(user.role)} replace />;
  }
  return <Navigate to="/login" replace />;
}

export function AppRoutes() {
  return (
    <>
      <PwaStatusBar />
      <Routes>
      <Route path="/" element={<RootRedirect />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route path="/forgot-password" element={<ForgotResetPasswordPage />} />
      <Route path="/offline" element={<OfflineFallbackPage />} />
      <Route path="/verify/:token" element={<PublicVerifyPage />} />

      <Route
        path="/worker"
        element={
          <RoleGuard allowedRoles={["WORKER"]}>
            <WorkerShell />
          </RoleGuard>
        }
      >
        <Route index element={<WorkerDashboardPage />} />
        <Route path="profile" element={<WorkerProfilePage />} />
        <Route path="experience" element={<WorkerExperiencePage />} />
        <Route path="skills" element={<WorkerSkillsPage />} />
        <Route path="qualifications" element={<WorkerQualificationsPage />} />
        <Route path="assessment" element={<WorkerAssessmentsPage />} />
        <Route path="gaps" element={<WorkerSkillGapsPage />} />
        <Route path="training" element={<WorkerTrainingPage />} />
        <Route path="reports" element={<WorkerReportsPage />} />
        <Route path="appeals" element={<WorkerAppealsPage />} />
        <Route path="notifications" element={<NotificationsPage />} />
        <Route path="help" element={<HelpCentrePage />} />
        {WORKER_NAV_ITEMS.filter(
          (item) =>
            !item.end &&
            ![
              "/worker/profile",
              "/worker/experience",
              "/worker/skills",
              "/worker/qualifications",
              "/worker/assessment",
              "/worker/gaps",
              "/worker/training",
              "/worker/reports",
              "/worker/appeals",
              "/worker/notifications",
              "/worker/help",
            ].includes(item.to),
        ).map((item) => (
          <Route
            key={item.to}
            path={item.to.replace("/worker/", "")}
            element={<SectionPlaceholder titleKey={item.labelKey} />}
          />
        ))}
      </Route>

      <Route
        path="/assessor"
        element={
          <RoleGuard allowedRoles={["ASSESSOR"]}>
            <AssessorShell />
          </RoleGuard>
        }
      >
        <Route index element={<AssessorDashboardPage />} />
        <Route path="candidates" element={<AssessorCandidatesPage />} />
        <Route path="candidates/:assignmentId" element={<AssessorCandidateDetailPage />} />
        <Route
          path="candidates/:assignmentId/qualification"
          element={<AssessorQualificationReviewPage />}
        />
        <Route path="candidates/:assignmentId/start" element={<AssessorStartAssessmentPage />} />
        <Route path="candidates/:assignmentId/checklist" element={<AssessorChecklistPage />} />
        <Route path="candidates/:assignmentId/evidence" element={<EvidenceCapturePage />} />
        <Route path="checklist" element={<AssessorChecklistPage />} />
        <Route path="evidence" element={<EvidenceCapturePage />} />
        <Route path="uploads" element={<UploadQueuePage />} />
        <Route path="verify" element={<EvidenceVerifyListPage />} />
        <Route path="candidates/:assignmentId/verify" element={<EvidenceVerifyListPage />} />
        <Route
          path="candidates/:assignmentId/verify/:evidenceId"
          element={<EvidenceVerificationPlayerPage />}
        />
        <Route path="schedule" element={<AssessorSchedulePage />} />
        <Route path="gaps" element={<AssessorSkillGapReviewPage />} />
        <Route
          path="candidates/:assignmentId/gaps"
          element={<AssessorSkillGapReviewPage />}
        />
        <Route path="training" element={<AssessorTrainingReviewPage />} />
        <Route path="training/enrolments" element={<AssessorTrainingEnrolmentsPage />} />
        <Route
          path="candidates/:assignmentId/training"
          element={<AssessorTrainingReviewPage />}
        />
        <Route path="consistency" element={<AssessorConsistencyPage />} />
        <Route path="offline" element={<OfflineAssessmentsPage />} />
        <Route path="reports" element={<AssessorReportPage />} />
        <Route path="candidates/:assignmentId/reports" element={<AssessorReportPage />} />
        <Route path="sync" element={<OfflineSyncPage />} />
        {ASSESSOR_NAV_ITEMS.filter(
          (item) =>
            !item.end &&
            ![
              "/assessor/candidates",
              "/assessor/schedule",
              "/assessor/checklist",
              "/assessor/evidence",
              "/assessor/uploads",
              "/assessor/verify",
              "/assessor/gaps",
              "/assessor/training",
              "/assessor/consistency",
              "/assessor/offline",
              "/assessor/reports",
              "/assessor/sync",
              "/corrections",
              "/appeals",
              "/notifications",
              "/help",
            ].includes(item.to),
        ).map((item) => (
          <Route
            key={item.to}
            path={item.to.replace("/assessor/", "")}
            element={<SectionPlaceholder titleKey={item.labelKey} />}
          />
        ))}
      </Route>

      <Route
        path="/admin"
        element={
          <RoleGuard allowedRoles={["ADMIN"]}>
            <AdminShell />
          </RoleGuard>
        }
      >
        <Route index element={<AdminDashboardPage />} />
        <Route path="users" element={<AdminUsersPage />} />
        <Route path="assessors" element={<AdminAssessorsPage />} />
        <Route path="assessments" element={<AdminAssessmentsPage />} />
        <Route path="qualifications" element={<AdminQualificationsPage />} />
        <Route path="qualifications/import" element={<AdminQualificationImportPage />} />
        <Route path="qualifications/:qualificationId" element={<AdminQualificationDetailPage />} />
        <Route path="evidence" element={<AdminEvidencePage />} />
        <Route path="training" element={<AdminTrainingPage />} />
        <Route path="ai" element={<AdminAIMonitoringPage />} />
        <Route path="gaps" element={<AdminAnalyticsPage />} />
        <Route path="analytics" element={<AdminAnalyticsPage />} />
        <Route path="quality" element={<AdminAssessorQualityPage />} />
        <Route path="reports" element={<AdminReportsPage />} />
        <Route path="corrections" element={<AdminCorrectionsPage />} />
        <Route path="notifications" element={<AdminNotificationsPage />} />
        <Route path="audit" element={<AdminAuditPage />} />
        <Route path="retention" element={<AdminRetentionPage />} />
        <Route path="settings" element={<AdminSettingsPage />} />
        {ADMIN_NAV_ITEMS.filter(
          (item) =>
            !item.end &&
            ![
              "/admin/users",
              "/admin/assessors",
              "/admin/assessments",
              "/admin/qualifications",
              "/admin/evidence",
              "/admin/training",
              "/admin/ai",
              "/admin/gaps",
              "/admin/quality",
              "/admin/reports",
              "/admin/corrections",
              "/admin/notifications",
              "/admin/audit",
              "/admin/retention",
              "/admin/settings",
              "/appeals",
            ].includes(item.to),
        ).map((item) => (
          <Route
            key={item.to}
            path={item.to.replace("/admin/", "")}
            element={<SectionPlaceholder titleKey={item.labelKey} />}
          />
        ))}
      </Route>

      <Route
        path="/reviewer"
        element={
          <RoleGuard allowedRoles={["AWARDING_REVIEWER"]}>
            <ReviewerShell />
          </RoleGuard>
        }
      >
        <Route index element={<ReviewerQueuePage />} />
        <Route path="reports/:reportId" element={<ReviewerDecisionPage />} />
        {REVIEWER_NAV_ITEMS.filter(
          (item) =>
            !item.end &&
            !["/corrections", "/appeals", "/notifications", "/help"].includes(item.to),
        ).map((item) => (
          <Route
            key={item.to}
            path={item.to.replace("/reviewer/", "")}
            element={<SectionPlaceholder titleKey={item.labelKey} />}
          />
        ))}
      </Route>

      <Route
        element={
          <RoleGuard allowedRoles={["WORKER", "ASSESSOR", "ADMIN", "AWARDING_REVIEWER"]}>
            <AuthenticatedRoleShell />
          </RoleGuard>
        }
      >
        <Route path="/notifications" element={<NotificationsPage />} />
        <Route path="/notifications/preferences" element={<NotificationSettingsPage />} />
        <Route path="/help" element={<HelpCentrePage />} />
      </Route>

      <Route
        element={
          <RoleGuard allowedRoles={["ADMIN", "AWARDING_REVIEWER", "ASSESSOR"]}>
            <AuthenticatedRoleShell />
          </RoleGuard>
        }
      >
        <Route path="/appeals" element={<AppealsQueuePage />} />
        <Route path="/corrections" element={<AdminCorrectionsPage />} />
      </Route>

      <Route path="*" element={<RootRedirect />} />
    </Routes>
    </>
  );
}
