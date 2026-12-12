import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AdminAssessorQualityPage } from "../features/quality/AdminAssessorQualityPage";
import { AssessorConsistencyPage } from "../features/quality/AssessorConsistencyPage";
import "../i18n";
import { apiClient } from "../services/apiClient";

function renderWithQuery(ui: React.ReactElement, initialPath: string, routePath: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialPath]}>
        <ToastContainer />
        <Routes>
          <Route path={routePath} element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("P20 Assessor Consistency & Admin Quality UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders blinded BASELINE vs SKILLBRIDGE reviews, playback evidence, min-30 personal threshold, and unlocked comparison disputes", async () => {
    vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
      if (url === "/assessor-quality/reviews") {
        return {
          data: {
            data: [
              {
                reviewer_assignment_id: 1,
                assignment_id: 41,
                study_code: "STD-BASE01",
                qualification_code: "QP-TAILOR-1",
                qualification_title: "Apparel Tailor",
                qualification_version: "v1",
                condition: "BASELINE",
                role: "SECOND",
                status: "IN_PROGRESS",
                due_at: null,
                started_at: "2026-12-07T08:00:00Z",
                submitted_at: null,
                total_criteria: 1,
                scored_criteria: 0,
              },
              {
                reviewer_assignment_id: 2,
                assignment_id: 42,
                study_code: "STD-SB02",
                qualification_code: "QP-TAILOR-1",
                qualification_title: "Apparel Tailor",
                qualification_version: "v1",
                condition: "SKILLBRIDGE",
                role: "SECOND",
                status: "SUBMITTED",
                due_at: null,
                started_at: "2026-12-07T08:00:00Z",
                submitted_at: "2026-12-07T09:00:00Z",
                total_criteria: 1,
                scored_criteria: 1,
              },
            ],
          },
        };
      }
      if (url === "/assessor-quality/reviews/1/checklist") {
        return {
          data: {
            data: {
              reviewer_assignment_id: 1,
              assignment_id: 41,
              study_code: "STD-BASE01",
              qualification_code: "QP-TAILOR-1",
              qualification_title: "Apparel Tailor",
              qualification_version: "v1",
              condition: "BASELINE",
              role: "SECOND",
              status: "IN_PROGRESS",
              read_only: false,
              official_non_mutation_notice:
                "Quality review scores and dispute resolutions NEVER alter official assessment results.",
              baseline_information_notice:
                "Baseline condition evaluates interface and information differences together.",
              criteria: [
                {
                  criterion_id: 101,
                  nos_id: 10,
                  nos_code: "NOS-01",
                  nos_title: "Stitching",
                  criterion_code: "CRIT-01",
                  description: "Inspect seam finish",
                  scoring_type: "NUMERIC",
                  max_score: "3.00",
                  required_level: "2.00",
                  mandatory: true,
                  safety_critical: false,
                  allowed_outcomes: null,
                  rubric_title: null,
                  rubric_levels: null,
                  own_score: null,
                  own_outcome: null,
                  own_note: null,
                  own_version: 1,
                },
              ],
              verified_evidence: [],
            },
          },
        };
      }
      if (url === "/assessor-quality/me") {
        return {
          data: {
            data: {
              visible: false,
              items_count: 12,
              min_required: 30,
              notice: "Personal consistency stats require at least 30 scored review items.",
              buckets: [],
            },
          },
        };
      }
      if (url === "/assessor-quality/assignments/42/comparison") {
        return {
          data: {
            data: {
              assignment_id: 42,
              study_code: "STD-SB02",
              qualification_code: "QP-TAILOR-1",
              qualification_title: "Apparel Tailor",
              qualification_version: "v1",
              unlocked: true,
              official_non_mutation_notice:
                "Quality reviews NEVER alter official assessment results.",
              metrics_before_discussion_notice:
                "Agreement metrics use pre-discussion ratings only.",
              criteria: [
                {
                  criterion_id: 101,
                  nos_code: "NOS-01",
                  criterion_code: "CRIT-01",
                  description: "Inspect seam finish",
                  scoring_type: "NUMERIC",
                  max_score: "3.00",
                  rubric_levels: [],
                  entries: [
                    {
                      rater_pseudo_code: "Original Assessor",
                      rater_role: "ORIGINAL_ASSESSOR",
                      condition: null,
                      score: "2.00",
                      outcome: null,
                      note: null,
                    },
                    {
                      rater_pseudo_code: "RTR-AAA111",
                      rater_role: "SECOND",
                      condition: "SKILLBRIDGE",
                      score: "1.00",
                      outcome: null,
                      note: "Loose hem",
                    },
                  ],
                  differs: true,
                  difference_summary: "Score difference: 1.00",
                  verified_evidence: [],
                  disputes: [],
                },
              ],
            },
          },
        };
      }
      throw new Error(`Unexpected GET ${url}`);
    }) as typeof apiClient.get);

    const postSpy = vi.spyOn(apiClient, "post").mockResolvedValue({
      data: {
        data: {
          id: 77,
          assignment_id: 42,
          criterion_id: 101,
          status: "OPEN",
          opened_by: 5,
          opened_at: "2026-12-07T10:00:00Z",
          resolution_note: "Hem border check",
          resolved_by: null,
          resolved_at: null,
          final_value: null,
          adjudicator_review_id: null,
          is_synthetic: false,
        },
      },
    });

    renderWithQuery(<AssessorConsistencyPage />, "/assessor/consistency", "/assessor/consistency");

    await waitFor(() => expect(screen.getByText("STD-BASE01")).toBeInTheDocument());
    expect(screen.getByText("STD-SB02")).toBeInTheDocument();

    // Open BASELINE review -> shows baseline & non-mutation notices, hides evidence
    fireEvent.click(screen.getByRole("button", { name: "Open Blinded Review" }));
    await waitFor(() =>
      expect(screen.getByText("Baseline Condition (Unstructured Checklist)")).toBeInTheDocument(),
    );
    expect(screen.queryByText("Verified Evidence (Playback Only)")).not.toBeInTheDocument();

    // Switch to My Quality Stats -> min-30 threshold message displayed
    fireEvent.click(screen.getByRole("button", { name: "My Quality Stats" }));
    await waitFor(() =>
      expect(screen.getByText("Minimum Review Volume Required")).toBeInTheDocument(),
    );
    expect(screen.getByText("Scored items: 12 / 30")).toBeInTheDocument();

    // Switch to Comparison & Disputes -> load assignment 42
    fireEvent.click(screen.getByRole("button", { name: "Comparison & Disputes" }));
    fireEvent.change(screen.getByPlaceholderText("e.g. 12"), { target: { value: "42" } });
    fireEvent.click(screen.getByRole("button", { name: "Load Comparison" }));

    await waitFor(() => expect(screen.getByText("Differs")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Open Dispute" }));
    await waitFor(() => expect(postSpy).toHaveBeenCalledWith("/assessor-quality/disputes", expect.anything()));
  });

  it("renders Admin Assessor Quality analytics, explainer, consent exclusions, and prominent synthetic data banner", async () => {
    vi.spyOn(apiClient, "get").mockImplementation((async (
      url: string,
      config?: { params?: Record<string, unknown> },
    ) => {
      if (url === "/quality/analytics") {
        const inc = Boolean(config?.params?.include_synthetic);
        return {
          data: {
            data: {
              engine_version: "1.0.0",
              input_fingerprint: inc ? "fp-synthetic-123" : "fp-real-456",
              cached_from_fingerprint: true,
              is_synthetic_included: inc,
              synthetic_warning_banner: inc
                ? "SYNTHETIC SIMULATION DATA INCLUDED — demonstration only."
                : null,
              official_non_mutation_notice:
                "Official assessment results are never altered.",
              baseline_information_notice:
                "Baseline comparison reflects interface and information together.",
              metrics_before_discussion_notice:
                "Metrics reflect pre-discussion scores only.",
              rubric_clarity_notice:
                "High disagreement highlights criteria to clarify.",
              total_assessments: inc ? 24 : 2,
              total_valid_items: inc ? 96 : 6,
              not_rated_by_both_count: 3,
              excluded_by_consent_count: 1,
              consent_exclusion_dates: ["2026-12-06"],
              bootstrap_resamples_requested: 1000,
              bootstrap_resamples_completed: 1000,
              overall_buckets: [
                {
                  scoring_type: "NUMERIC_DISCRETE",
                  n_items: inc ? 24 : 2,
                  n_assessments: inc ? 24 : 2,
                  not_rated_by_both_count: 1,
                  exact_agreement_rate: "0.7500",
                  mean_absolute_difference: "0.2500",
                  metrics: [
                    {
                      metric: "weighted_kappa",
                      value: "0.7800",
                      ci_low: "0.6100",
                      ci_high: "0.9100",
                      n_items: inc ? 24 : 2,
                      n_raters: 2,
                      method: "cluster_bootstrap",
                      warnings: [],
                    },
                  ],
                },
              ],
              condition_buckets: {},
              condition_comparisons: inc
                ? [
                    {
                      scoring_type: "NUMERIC_DISCRETE",
                      metric_name: "weighted_kappa",
                      available: true,
                      unavailable_reason: null,
                      baseline_assessments: 12,
                      skillbridge_assessments: 12,
                      baseline_reviewers: 3,
                      skillbridge_reviewers: 3,
                      baseline_value: "0.4200",
                      baseline_ci_low: "0.2100",
                      baseline_ci_high: "0.6000",
                      skillbridge_value: "0.8900",
                      skillbridge_ci_low: "0.7800",
                      skillbridge_ci_high: "0.9700",
                      observed_difference: "0.4700",
                      difference_ci_low: "0.2400",
                      difference_ci_high: "0.6900",
                      bootstrap_resamples_completed: 1000,
                      warnings: [],
                    },
                  ]
                : [],
              most_disputed_criteria: [],
              rubric_ambiguity: [],
              trend: [],
              warnings: [],
            },
          },
        };
      }
      if (url === "/quality/reviewer-assignments") {
        return { data: { data: [] } };
      }
      throw new Error(`Unexpected GET ${url}`);
    }) as typeof apiClient.get);

    renderWithQuery(<AdminAssessorQualityPage />, "/admin/quality", "/admin/quality");

    await waitFor(() =>
      expect(screen.getByText("How to read this dashboard")).toBeInTheDocument(),
    );
    expect(screen.getByText("2026-12-06")).toBeInTheDocument();
    expect(screen.queryByText(/SYNTHETIC SIMULATION DATA INCLUDED/)).not.toBeInTheDocument();

    // Toggle synthetic data checkbox -> banner appears loudly!
    const synToggle = screen.getByLabelText("Include synthetic simulation data");
    fireEvent.click(synToggle);
    await waitFor(() =>
      expect(screen.getByText(/SYNTHETIC SIMULATION DATA INCLUDED/)).toBeInTheDocument(),
    );
    expect(screen.getByText(/0\.4700/)).toBeInTheDocument();
  });
});
