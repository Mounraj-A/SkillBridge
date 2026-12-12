import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { VoiceInputRecorder } from "../features/worker/VoiceInputRecorder";
import { apiClient } from "../services/apiClient";

describe("VoiceInputRecorder", () => {
  it("prompts for MEDIA and AI consent when missing", () => {
    render(
      <MemoryRouter>
        <VoiceInputRecorder
          hasMediaConsent={false}
          hasAiConsent={false}
          onUseTranscript={vi.fn()}
        />
      </MemoryRouter>,
    );

    expect(
      screen.getByText(/voice recording and transcription require both media and ai consent/i),
    ).toBeInTheDocument();
  });

  it("shows clear message when microphone permission is denied", async () => {
    const getUserMediaMock = vi
      .fn()
      .mockRejectedValue(new DOMException("Denied", "NotAllowedError"));
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: getUserMediaMock },
    });
    vi.stubGlobal("MediaRecorder", class {});

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <VoiceInputRecorder
          hasMediaConsent={true}
          hasAiConsent={true}
          onUseTranscript={vi.fn()}
        />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("button", { name: /start recording/i }));
    expect(await screen.findByText(/microphone permission was denied/i)).toBeInTheDocument();

    vi.unstubAllGlobals();
  });

  it("records, stops MediaStream tracks, polls transcription, and inserts editable transcript", async () => {
    const trackStop = vi.fn();
    const fakeStream = {
      getTracks: () => [{ stop: trackStop }],
    } as unknown as MediaStream;

    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue(fakeStream) },
    });

    class FakeMediaRecorder {
      mimeType = "audio/webm";
      state = "inactive";
      ondataavailable: ((ev: BlobEvent) => void) | null = null;
      onstop: (() => void) | null = null;
      start() {
        this.state = "recording";
      }
      stop() {
        this.state = "inactive";
        this.ondataavailable?.({ data: new Blob(["audio"], { type: "audio/webm" }) } as BlobEvent);
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", FakeMediaRecorder);

    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    const createMock = vi.fn(() => "blob:fake-audio");
    const revokeMock = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createMock });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeMock });

    const postSpy = vi.spyOn(apiClient, "post").mockResolvedValue({
      data: {
        success: true,
        data: { task_id: "task-voice-1", status: "PENDING" },
        error: null,
        traceId: "t1",
      },
    });
    const getSpy = vi
      .spyOn(apiClient, "get")
      .mockResolvedValueOnce({
        data: {
          success: true,
          data: {
            task_id: "task-voice-1",
            task_type: "SPEECH_TRANSCRIBE",
            status: "PROCESSING",
            language_hint: "ta",
            result: null,
            error_message: null,
            model_name: null,
            model_version: null,
            created_at: "2026-12-04T00:00:00Z",
            updated_at: "2026-12-04T00:00:00Z",
          },
          error: null,
          traceId: "t2",
        },
      })
      .mockResolvedValueOnce({
        data: {
          success: true,
          data: {
            task_id: "task-voice-1",
            task_type: "SPEECH_TRANSCRIBE",
            status: "COMPLETED",
            language_hint: "ta",
            result: { text: "நான் பிளவுஸ் தைப்பேன்", language: "ta", segments: [] },
            error_message: null,
            model_name: "faster-whisper-tiny",
            model_version: "faster-whisper",
            created_at: "2026-12-04T00:00:00Z",
            updated_at: "2026-12-04T00:00:00Z",
          },
          error: null,
          traceId: "t3",
        },
      });

    const onUseTranscript = vi.fn();
    const user = userEvent.setup();

    const { unmount } = render(
      <MemoryRouter>
        <VoiceInputRecorder
          hasMediaConsent={true}
          hasAiConsent={true}
          onUseTranscript={onUseTranscript}
          pollDelaysMs={[10, 10, 10]}
        />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("button", { name: /start recording/i }));
    await user.click(screen.getByRole("button", { name: /stop recording/i }));

    expect(trackStop).toHaveBeenCalled();
    expect(postSpy).toHaveBeenCalledWith(
      "/ai/transcribe",
      expect.any(FormData),
      expect.objectContaining({ headers: { "Content-Type": "multipart/form-data" } }),
    );
    const transcriptBox = await screen.findByLabelText(/editable transcript/i);
    expect(transcriptBox).toHaveValue("நான் பிளவுஸ் தைப்பேன்");

    await user.type(transcriptBox, " (edited)");
    await user.click(screen.getByRole("button", { name: /use transcript as description/i }));
    expect(onUseTranscript).toHaveBeenCalledWith("நான் பிளவுஸ் தைப்பேன் (edited)");

    unmount();
    expect(revokeMock).toHaveBeenCalledWith("blob:fake-audio");

    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: origCreate });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: origRevoke });
    getSpy.mockRestore();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });
});
