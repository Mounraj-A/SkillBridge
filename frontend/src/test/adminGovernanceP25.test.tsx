import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { useAuthStore } from "../features/auth/store";
import { AdminAIMonitoringPage } from "../features/governance/AdminAIMonitoringPage";
import { AdminAnalyticsPage } from "../features/governance/AdminAnalyticsPage";
import { AdminAuditPage } from "../features/governance/AdminAuditPage";
import { AdminCorrectionsPage } from "../features/governance/AdminCorrectionsPage";
import { AdminRetentionPage } from "../features/governance/AdminRetentionPage";
import { AdminSettingsPage } from "../features/governance/AdminSettingsPage";
import * as govApi from "../features/governance/api";
import "../i18n";

function renderGovPage(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ToastContainer />
        <Routes>
          <Route path="*" element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("P25 Admin Analytics, Audit Viewer & Governance UI", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    useAuthStore.getState().clearSession();
  });

  it("renders analytics with suppression banner, complementary suppressed cell, and definitions", () => {
    vi.spyOn(govApi, "useAdminAnalyticsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        generated_at: "2026-12-09T10:00:00Z",
        computed_at: "2026-12-09T10:00:00Z",
        cache_hit: true,
        cache_ttl_seconds: 300,
        suppression_threshold: 5,
        filters: {},
        metric_definitions: { trade_counts: "Distinct workers per trade." },
        registrations_over_time: { total: 8, total_suppressed: false, items: [] },
        trade_counts: {
          total: 8,
          total_suppressed: false,
          items: [
            {
              key: "Plumbing",
              label: "Plumbing",
              count: null,
              distinct_persons: null,
              suppressed: true,
              suppression_reason: "SMALL_CELL",
              display: "fewer than 5",
              extra: {},
            },
          ],
        },
        qualification_counts: { total: 0, total_suppressed: false, items: [] },
        assessment_funnel: [],
        competency_distribution: { total: 0, total_suppressed: false, items: [] },
        most_common_gaps: { items: [], suppressed_criteria_count: 1 },
        training_summary: {
          plans_recommended: 0,
          plans_suppressed: false,
          enrolments_active_or_started: 0,
          enrolments_started_suppressed: false,
          enrolments_completed: 0,
          enrolments_completed_suppressed: false,
          median_completion_days: null,
          median_suppressed: false,
          distinct_workers_recommended: 0,
          distinct_workers_enrolled: 0,
          distinct_workers_completed: 0,
        },
        reassessment_count: 0,
        reassessment_suppressed: false,
        reassessment_display: "0",
        evidence_statistics: {
          by_type_and_status: { total: 0, total_suppressed: false, items: [] },
          rejection_rate_pct: 0,
          rejection_rate_suppressed: false,
          processing_failure_rate_pct: 0,
          processing_failure_rate_suppressed: false,
          median_processing_seconds: null,
          median_processing_suppressed: false,
        },
        assessor_workload: { buckets: [], suppressed: false, total_active_assessors: 0 },
        notification_deliveries: { total: 0, total_suppressed: false, items: [] },
        report_statuses: { total: 0, total_suppressed: false, items: [] },
        decision_counts: { total: 0, total_suppressed: false, items: [] },
        appeal_counts: { total: 0, total_suppressed: false, items: [] },
      },
    } as never);

    renderGovPage(<AdminAnalyticsPage />);
    expect(screen.getByText(/Platform Analytics/i)).toBeInTheDocument();
    expect(screen.getAllByText(/fewer than 5/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Plumbing/i).length).toBeGreaterThan(0);
  });

  it("renders audit viewer with sanitized entries and verification controls", () => {
    vi.spyOn(govApi, "useAuditLogsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        items: [
          {
            id: 99,
            created_at: "2026-12-09T10:00:00Z",
            action: "CORRECTION_REQUEST_CREATED",
            entity: "correction_request",
            entity_id: "12",
            actor_id: "3",
            actor_role: "ASSESSOR",
            old_summary: {},
            new_summary: { reason: "[REDACTED]" },
            hash_prefix: "abcdef123456",
            prev_hash_prefix: "000000000000",
          },
        ],
        limit: 25,
        direction: "older",
        next_cursor_id: 99,
        has_more: true,
      },
    } as never);
    vi.spyOn(govApi, "useVerifyAuditChainMutation").mockReturnValue({
      isPending: false,
      mutateAsync: vi.fn(),
    } as never);

    renderGovPage(<AdminAuditPage />);
    expect(screen.getByText(/Audit Trail Viewer/i)).toBeInTheDocument();
    expect(screen.getByText(/\[REDACTED\]/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Verify Hash Chain/i })).toBeInTheDocument();
  });

  it("renders maker-checker corrections side-by-side snapshots and FINAL decision block", () => {
    useAuthStore.getState().setSession({
      accessToken: "tok",
      refreshToken: "ref",
      user: {
        id: 2,
        name: "Admin",
        mobile: "9999999999",
        email: "admin@skillbridge.local",
        role: "ADMIN",
        status: "ACTIVE",
        language: "en",
      },
    });
    vi.spyOn(govApi, "useCorrectionRequestsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: [
        {
          id: 7,
          subject_type: "RESULT",
          subject_id: 21,
          assignment_id: 5,
          requested_by: 4,
          reason: "Re-checked gauge reading",
          proposed_change: { score: "8.00" },
          original_snapshot: { score: "6.00" },
          status: "PENDING",
          decided_by: null,
          decided_at: null,
          decision_note: null,
          applied_at: null,
          applied_ref: null,
          expires_at: "2026-12-23T00:00:00Z",
          version: 1,
          created_at: "2026-12-09T00:00:00Z",
          blocked_by_final_decision: true,
          apply_supported: true,
        },
      ],
    } as never);

    renderGovPage(<AdminCorrectionsPage />);
    expect(screen.getByText(/Original Frozen Snapshot/i)).toBeInTheDocument();
    expect(screen.getByText(/Proposed Change/i)).toBeInTheDocument();
    expect(screen.getByText(/FINAL decision blocks apply/i)).toBeInTheDocument();
    expect(screen.getByText(/Admins cannot decide official RESULT corrections/i)).toBeInTheDocument();
  });

  it("renders retention disabled banner, settings new-sessions notice, and AI synthetic badge", () => {
    vi.spyOn(govApi, "useRetentionReportQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        execute_enabled: false,
        environment: "development",
        allowed_environments: ["development"],
        max_rows_per_run: 500,
        dry_run_max_age_hours: 24,
        excluded_legal_review_note: "Worker documents excluded pending legal review.",
        supported_categories: ["expired_upload_sessions"],
        runs: [],
      },
    } as never);
    renderGovPage(<AdminRetentionPage />);
    expect(screen.getByText(/RETENTION_EXECUTE_ENABLED=false/i)).toBeInTheDocument();
    cleanup();

    vi.spyOn(govApi, "useSystemSettingsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        security_notice: "Security and session lifetime changes apply to NEW sessions only.",
        settings: [
          {
            key: "password_min_length",
            value: 8,
            value_type: "int",
            security_sensitive: true,
            hard_min: 8,
            hard_max: 128,
            description: "Min password length.",
          },
        ],
      },
    } as never);
    renderGovPage(<AdminSettingsPage />);
    expect(screen.getByText(/apply to NEW sessions only/i)).toBeInTheDocument();
    cleanup();

    vi.spyOn(govApi, "useAiModelsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        monitoring_only_statement: "Monitoring-only: cannot alter official outcomes.",
        log_retention_days: 30,
        models: [
          {
            id: 1,
            name: "skill-gap",
            kind: "RULE_ENGINE",
            version: "v1.0",
            description: "Rule engine",
            status: "ACTIVE",
            config_hash: "0123456789abcdef",
            registered_at: "2026-12-09T00:00:00Z",
            retired_at: null,
          },
        ],
      },
    } as never);
    vi.spyOn(govApi, "useAiMetricsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: {
        period_days: 7,
        log_retention_days: 30,
        monitoring_only_statement: "Monitoring-only",
        components: [],
      },
    } as never);
    vi.spyOn(govApi, "useAiEvaluationsQuery").mockReturnValue({
      isLoading: false,
      error: null,
      data: [
        {
          id: 1,
          model_id: 1,
          model_name: "skill-gap",
          name: "Bench 1",
          dataset_label: "synth",
          metrics: { f1: 0.9 },
          is_synthetic: true,
          notes: "Synthetic eval",
          uploaded_by: 1,
          uploaded_at: "2026-12-09T00:00:00Z",
        },
      ],
    } as never);
    renderGovPage(<AdminAIMonitoringPage />);
    expect(screen.getAllByText(/SYNTHETIC/i).length).toBeGreaterThan(0);
  });
});
