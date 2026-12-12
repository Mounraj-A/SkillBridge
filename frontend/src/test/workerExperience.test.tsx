import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ToastContainer } from "../components/ToastContainer";
import * as workerApi from "../features/worker/api";
import { WorkerExperiencePage } from "../features/worker/WorkerExperiencePage";
import { apiClient } from "../services/apiClient";

function renderExperiencePage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <WorkerExperiencePage />
        <ToastContainer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("WorkerExperiencePage", () => {
  it("saves draft preserving original_description verbatim and allows editing structured fields", async () => {
    const savedExp: workerApi.WorkExperience = {
      id: 11,
      worker_id: 1,
      trade: "Tailoring",
      role_title: "Tailor",
      employer_name: null,
      years_experience: 10,
      daily_activities: null,
      original_description: "  I stitch blouses and measure cloth  ",
      status: "DRAFT",
      created_at: "2026-12-04T00:00:00Z",
      updated_at: "2026-12-04T00:00:00Z",
    };

    let currentExps: workerApi.WorkExperience[] = [];
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/workers/me/experience") {
        return { data: { success: true, data: currentExps, error: null, traceId: "t1" } };
      }
      if (url === "/workers/me/documents") {
        return { data: { success: true, data: [], error: null, traceId: "t2" } };
      }
      if (url === "/consents") {
        return {
          data: { success: true, data: { current: {}, history: [] }, error: null, traceId: "t3" },
        };
      }
      throw new Error(`Unexpected GET ${url}`);
    });

    const postSpy = vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => {
      if (url === "/workers/me/experience") {
        currentExps = [savedExp];
        return { data: { success: true, data: savedExp, error: null, traceId: "t4" } };
      }
      throw new Error(`Unexpected POST ${url}`);
    });

    const putSpy = vi.spyOn(apiClient, "put").mockImplementation(async (url: string) => {
      if (url === "/workers/me/experience/11") {
        const updated = { ...savedExp, status: "SUBMITTED" as const };
        currentExps = [updated];
        return { data: { success: true, data: updated, error: null, traceId: "t5" } };
      }
      throw new Error(`Unexpected PUT ${url}`);
    });

    const user = userEvent.setup({ applyAccept: false });
    renderExperiencePage();

    await screen.findByLabelText(/original description/i);
    await user.type(screen.getByLabelText(/^trade/i), "Tailoring");
    await user.type(screen.getByLabelText(/role \/ job title/i), "Tailor");
    await user.type(
      screen.getByLabelText(/original description/i),
      "  I stitch blouses and measure cloth  ",
    );
    await user.click(screen.getByRole("button", { name: /save draft/i }));

    expect(postSpy).toHaveBeenCalledWith(
      "/workers/me/experience",
      expect.objectContaining({
        trade: "Tailoring",
        role_title: "Tailor",
        original_description: "  I stitch blouses and measure cloth  ",
        status: "DRAFT",
      }),
    );

    const editBtn = await screen.findByRole("button", { name: /editing experience #11/i });
    await user.click(editBtn);

    const origInput = screen.getByLabelText(/original description/i);
    expect(origInput).toHaveAttribute("readonly");

    await user.click(screen.getByRole("button", { name: /submit experience/i }));
    expect(putSpy).toHaveBeenCalledWith(
      "/workers/me/experience/11",
      expect.objectContaining({ status: "SUBMITTED" }),
    );

    vi.restoreAllMocks();
  });

  it("uploads document with selected doc_type and rejects unsupported file types", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "/consents") {
        return {
          data: { success: true, data: { current: {}, history: [] }, error: null, traceId: "t1" },
        };
      }
      return { data: { success: true, data: [], error: null, traceId: "t2" } };
    });

    const postSpy = vi.spyOn(apiClient, "post").mockResolvedValue({
      data: {
        success: true,
        data: {
          id: 1,
          worker_id: 1,
          doc_type: "EMPLOYER_LETTER",
          original_filename: "letter.pdf",
          storage_key: "workers/1/documents/abc.pdf",
          mime_type: "application/pdf",
          size_bytes: 2048,
          sha256: "abc",
          created_at: "2026-12-04T00:00:00Z",
        },
        error: null,
        traceId: "t3",
      },
    });

    const user = userEvent.setup({ applyAccept: false });
    renderExperiencePage();

    await screen.findByLabelText(/document type/i);
    await user.selectOptions(screen.getByLabelText(/document type/i), "EMPLOYER_LETTER");

    const fileInput = screen.getByLabelText(/choose file/i);
    const badFile = new File(["hello"], "malware.exe", { type: "application/octet-stream" });
    await user.upload(fileInput, badFile);
    expect(screen.getByText(/unsupported file type/i)).toBeInTheDocument();

    const pdfFile = new File(["%PDF-1.4"], "letter.pdf", { type: "application/pdf" });
    await user.upload(fileInput, pdfFile);
    await user.click(screen.getByRole("button", { name: /upload document/i }));

    expect(postSpy).toHaveBeenCalledWith(
      "/workers/me/documents",
      expect.any(FormData),
      expect.objectContaining({ headers: { "Content-Type": "multipart/form-data" } }),
    );
    const uploadedForm = postSpy.mock.calls[0][1] as FormData;
    expect(uploadedForm.get("doc_type")).toBe("EMPLOYER_LETTER");

    vi.restoreAllMocks();
  });
});
