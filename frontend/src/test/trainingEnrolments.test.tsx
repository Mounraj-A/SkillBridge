import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import { AdminTrainingReportSection } from "../features/admin/training/AdminTrainingReportSection";
import { AssessorTrainingEnrolmentsPage } from "../features/assessor/AssessorTrainingEnrolmentsPage";
import { WorkerTrainingPage } from "../features/worker/WorkerTrainingPage";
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
          <Route path="/assessor/training" element={<div>Assessor Review Route</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("P19b Training Enrolments, Proofs & Reporting UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders worker notice, enrol & prerequisite messages, progress label, proof validation, claim and withdraw confirmations", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/workers/me/training-plan") {
        return {
          data: {
            data: {
              assignment_id: 55,
              qualification_title: "Tailoring & Garment Stitching (ILLUSTRATIVE)",
              approved_at: "2026-12-07T08:00:00Z",
              message: "Suggested training to help you show your skills.",
              disclaimer: "This is not a certificate and not a pass/fail decision.",
              total_recommended_hours: "16.00",
              training_saved_hours: "104.00",
              training_saved_is_estimate: true,
              modules: [
                {
                  recommendation_id: 901,
                  title: "Fabric measurement (ILLUSTRATIVE)",
                  description: "Measuring basics.",
                  duration_hours: "8.00",
                  mode: "CLASSROOM",
                  languages: ["en", "ta"],
                  provider_name: "Coimbatore Hub",
                  provider_city: "Coimbatore",
                  prerequisites_text: null,
                  prerequisite_titles: [],
                  prerequisite_warnings: [],
                  availability_note: null,
                  resource_url: null,
                  can_enrol: true,
                  enrol_blocked_reason: null,
                  headline: "Suggested training to help you show this skill",
                  addressed_skills: ["Measure garment dimensions"],
                  reason: "Suggested training to help you show this skill.",
                },
                {
                  recommendation_id: 902,
                  title: "Advanced Overlock (ILLUSTRATIVE)",
                  description: "Advanced stitching.",
                  duration_hours: "8.00",
                  mode: "CLASSROOM",
                  languages: ["en"],
                  provider_name: "Coimbatore Hub",
                  provider_city: "Coimbatore",
                  prerequisites_text: null,
                  prerequisite_titles: ["Fabric measurement (ILLUSTRATIVE)"],
                  prerequisite_warnings: [],
                  availability_note: null,
                  resource_url: null,
                  can_enrol: false,
                  enrol_blocked_reason:
                    "Complete prerequisite training before requesting enrolment: Fabric measurement (ILLUSTRATIVE).",
                  headline: "Suggested training to help you show this skill",
                  addressed_skills: ["Operate overlock machine"],
                  reason: "Suggested training to help you show this skill.",
                },
              ],
              uncovered_skills: [],
            },
          },
        };
      }
      if (url === "/workers/me/training/enrolments") {
        return {
          data: {
            data: [
              {
                id: 301,
                plan_recommendation_id: 905,
                module_title: "Safety Drill (ILLUSTRATIVE)",
                module_description: "Safety practices.",
                duration_hours: "4.00",
                mode: "ONLINE",
                provider_name: "Coimbatore Hub",
                provider_city: "Coimbatore",
                status: "IN_PROGRESS",
                reported_progress_percent: 40,
                progress_is_self_reported: true,
                confirmed_without_proof: false,
                provider_reference_text: null,
                note: null,
                decision_reason: null,
                claim_valid: false,
                enrolled_at: "2026-12-06T09:00:00Z",
                started_at: "2026-12-06T10:00:00Z",
                completion_claimed_at: null,
                completed_at: null,
                confirmed_at: null,
                prerequisite_warnings: [],
                prerequisite_overridden: false,
                version: 3,
                created_at: "2026-12-06T08:00:00Z",
                updated_at: "2026-12-06T10:00:00Z",
                proofs: [
                  {
                    id: 71,
                    enrolment_id: 301,
                    original_filename: "blurry.jpg",
                    mime: "image/jpeg",
                    size_bytes: 1200,
                    sha256: "abc",
                    scan_status: "CLEAN",
                    uploaded_at: "2026-12-06T11:00:00Z",
                    review_status: "REJECTED",
                    reviewed_at: "2026-12-06T12:00:00Z",
                    review_comment: "Photo illegible",
                  },
                ],
                events: [
                  {
                    id: 1,
                    from_status: null,
                    to_status: "REQUESTED",
                    role: "WORKER",
                    reason: null,
                    confirmed_without_proof: false,
                    at: "2026-12-06T08:00:00Z",
                  },
                ],
              },
            ],
          },
        };
      }
      return { data: { data: [] } };
    });

    const postSpy = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { data: {} } });

    renderWithQuery(<WorkerTrainingPage />, "/worker/training", "/worker/training");

    expect(
      await screen.findByText(
        /Completing training does not change your assessment result\. Your assessor will decide about reassessment\./i,
      ),
    ).toBeInTheDocument();

    // Blocked prerequisite message visible + Enrol button enabled for eligible module
    expect(
      screen.getByText(/Complete prerequisite training before requesting enrolment/i),
    ).toBeInTheDocument();
    const enrolButtons = screen.getAllByRole("button", { name: /Request Enrolment/i });
    expect(enrolButtons[0]).toBeEnabled();
    expect(enrolButtons[1]).toBeDisabled();

    await user.click(enrolButtons[0]);
    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith("/workers/me/training/enrolments", {
        recommendation_id: 901,
      });
    });

    // Self-reported label, rejected proof feedback, and proof file validation
    expect(screen.getByText("In progress")).toBeInTheDocument();
    expect(screen.getByText("Requested")).toBeInTheDocument();
    expect(screen.getByText(/^Reported by you$/i)).toBeInTheDocument();
    expect(screen.getByText(/Photo illegible/i)).toBeInTheDocument();

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const badExe = new File(["MZ"], "malware.exe", { type: "application/x-msdownload" });
    fireEvent.change(fileInput, { target: { files: [badExe] } });
    expect(
      await screen.findByText(/Unsupported file type\. Allowed: PDF, JPG, PNG, DOCX\./i),
    ).toBeInTheDocument();

    // Claim completion opens confirmation before calling API
    await user.click(screen.getByRole("button", { name: /Claim Completion/i }));
    expect(screen.getByText(/Submit completion claim for review\?/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Confirm & Submit Claim/i }));
    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith(
        "/workers/me/training/enrolments/301/claim-completion",
        expect.objectContaining({ version: 3 }),
      );
    });

    // Withdraw opens confirmation before calling API
    await user.click(screen.getByRole("button", { name: /^Withdraw$/i }));
    expect(screen.getByText(/Are you sure you want to withdraw/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Confirm Withdraw/i }));
    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith(
        "/workers/me/training/enrolments/301/withdraw",
        expect.objectContaining({ version: 3 }),
      );
    });
  });

  it("renders assessor enrolments review, signed proof fetch, claim decision, reassessment hints, and admin report", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.startsWith("/training/enrolments/81/proofs/9/url")) {
        return {
          data: {
            data: {
              proof_id: 9,
              enrolment_id: 81,
              url: "https://minio.test/signed-proof",
              expires_in_seconds: 180,
              original_filename: "cert.pdf",
              mime: "application/pdf",
              disposition: "inline",
            },
          },
        };
      }
      if (url.startsWith("/training/enrolments")) {
        return {
          data: {
            data: {
              items: [
                {
                  id: 81,
                  worker_id: 5,
                  worker_name: "Lakshmi",
                  assignment_id: 55,
                  plan_id: 11,
                  plan_recommendation_id: 901,
                  module_id: 1,
                  module_code: "TM-ILL-MEAS-01",
                  module_revision: 1,
                  module_title: "Fabric measurement (ILLUSTRATIVE)",
                  provider_id: 1,
                  provider_name: "Coimbatore Hub",
                  status: "COMPLETION_CLAIMED",
                  reported_progress_percent: 100,
                  enrolled_at: "2026-12-06T08:00:00Z",
                  started_at: "2026-12-06T09:00:00Z",
                  completion_claimed_at: "2026-12-07T07:00:00Z",
                  completed_at: null,
                  confirmed_by: null,
                  confirmed_at: null,
                  confirmed_without_proof: false,
                  provider_reference_text: "BATCH-2026-12",
                  note: null,
                  decision_reason: null,
                  unmet_prerequisite_codes: [],
                  unmet_prerequisite_titles: [],
                  prerequisite_overridden: false,
                  prerequisite_override_reason: null,
                  claim_valid: true,
                  can_confirm_with_proof: false,
                  version: 2,
                  created_at: "2026-12-06T07:00:00Z",
                  updated_at: "2026-12-07T07:00:00Z",
                  proofs: [
                    {
                      id: 9,
                      enrolment_id: 81,
                      original_filename: "cert.pdf",
                      mime: "application/pdf",
                      size_bytes: 2048,
                      sha256: "def",
                      scan_status: "CLEAN",
                      uploaded_by: 5,
                      uploaded_at: "2026-12-07T06:50:00Z",
                      review_status: "PENDING",
                      reviewed_by: null,
                      reviewed_at: null,
                      review_comment: null,
                    },
                  ],
                  events: [],
                },
              ],
              total: 1,
              page: 1,
              page_size: 50,
            },
          },
        };
      }
      if (url === "/training/reassessment-hints") {
        return {
          data: {
            data: [
              {
                id: 501,
                notification_type: "TRAINING_COMPLETED_REASSESSMENT_HINT",
                title: "Training completed; consider reassessment",
                body: "A worker completed a recommended training module.",
                entity_type: "assessment_assignment",
                entity_id: "55",
                read_at: null,
                created_at: "2026-12-07T08:00:00Z",
              },
            ],
          },
        };
      }
      if (url.startsWith("/admin/training/completion-report?")) {
        return {
          data: {
            data: {
              items: [
                {
                  module_code: "TM-ILL-MEAS-01",
                  module_title: "Fabric measurement (ILLUSTRATIVE)",
                  provider_id: 1,
                  provider_name: "Coimbatore Hub",
                  provider_city: "Coimbatore",
                  total_enrolments: 4,
                  requested_count: 1,
                  enrolled_count: 0,
                  in_progress_count: 0,
                  completion_claimed_count: 0,
                  completed_count: 3,
                  withdrawn_count: 0,
                  declined_count: 0,
                  confirmed_without_proof_count: 1,
                  duration_sample_count: 2,
                  excluded_duration_count: 1,
                  avg_completion_hours: "5.50",
                  median_completion_hours: "5.50",
                },
              ],
              total: 1,
              page: 1,
              page_size: 20,
              overall_completed_count: 3,
              overall_confirmed_without_proof_count: 1,
              overall_duration_sample_count: 2,
              overall_excluded_duration_count: 1,
              overall_avg_completion_hours: "5.50",
              overall_median_completion_hours: "5.50",
            },
          },
        };
      }
      return { data: { data: [] } };
    });

    const postSpy = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { data: {} } });

    const rAssessor = renderWithQuery(
      <AssessorTrainingEnrolmentsPage />,
      "/assessor/training/enrolments",
      "/assessor/training/enrolments",
    );

    expect(
      await screen.findByText(/Training completed; consider reassessment/i),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Completion submitted").length).toBeGreaterThanOrEqual(2);

    // Fetch signed proof URL on click
    await user.click(screen.getByRole("button", { name: /View Proof/i }));
    expect(await screen.findByRole("link", { name: /Open Proof Document/i })).toHaveAttribute(
      "href",
      "https://minio.test/signed-proof",
    );

    // Rejecting proof without comment shows validation error; accepting calls API
    await user.click(screen.getByRole("button", { name: /Accept Proof/i }));
    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith("/training/enrolments/81/proofs/9/review", {
        decision: "ACCEPTED",
        comment: undefined,
      });
    });

    // Confirm completion without proof requires written reason
    await user.click(screen.getByRole("button", { name: /Confirm Completion/i }));
    expect(
      await screen.findByText(/Attach an accepted proof or enter a written confirmation reason/i),
    ).toBeInTheDocument();

    await user.type(
      screen.getByPlaceholderText(/Written reason/i),
      "Confirmed via signed attendance roster",
    );
    await user.click(screen.getByRole("button", { name: /Confirm Completion/i }));
    await waitFor(() => {
      expect(postSpy).toHaveBeenCalledWith("/training/enrolments/81/confirm-completion", {
        version: 2,
        reason: "Confirmed via signed attendance roster",
      });
    });
    rAssessor.unmount();

    // Admin Completion Report section
    renderWithQuery(
      <AdminTrainingReportSection />,
      "/admin/training",
      "/admin/training",
    );
    expect(await screen.findByText(/TM-ILL-MEAS-01/i)).toBeInTheDocument();
    expect(screen.getAllByText(/5\.50 h/).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /Download CSV/i })).toBeInTheDocument();
  });
});
