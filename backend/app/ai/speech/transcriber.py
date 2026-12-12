from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import settings


@dataclass(frozen=True)
class TranscriptionSegment:
    """Single timestamped speech segment."""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptionResult:
    """Result from faster-whisper speech-to-text."""

    text: str
    language: str
    segments: list[TranscriptionSegment]
    model_name: str
    model_version: str


class SpeechTranscriber:
    """faster-whisper speech-to-text service supporting English and Tamil."""

    model_version = "faster-whisper"

    def __init__(
        self,
        *,
        model_size: str = settings.WHISPER_MODEL_SIZE,
        cache_dir: str = settings.AI_MODEL_CACHE_DIR,
        offline_only: bool = settings.AI_OFFLINE_ONLY,
    ) -> None:
        self.model_size = model_size
        self.cache_dir = Path(cache_dir) / "whisper"
        self.offline_only = offline_only
        self._model: Any | None = None

    def _get_model(self) -> Any:
        if self._model is not None:
            return self._model

        from faster_whisper import WhisperModel

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._model = WhisperModel(
                self.model_size,
                device="cpu",
                compute_type="int8",
                download_root=str(self.cache_dir),
                local_files_only=True,
            )
        except Exception:
            if self.offline_only:
                raise
            self._model = WhisperModel(
                self.model_size,
                device="cpu",
                compute_type="int8",
                download_root=str(self.cache_dir),
                local_files_only=False,
            )
        return self._model

    def transcribe_file(
        self,
        audio_path: str | Path,
        *,
        language: str | None = None,
    ) -> TranscriptionResult:
        """Transcribe an audio file using faster-whisper."""
        model = self._get_model()
        lang_arg = language if language in {"en", "ta"} else None
        raw_segments, info = model.transcribe(
            str(audio_path),
            language=lang_arg,
            beam_size=1,
        )
        segments: list[TranscriptionSegment] = []
        texts: list[str] = []
        for seg in raw_segments:
            cleaned = str(seg.text).strip()
            if cleaned:
                texts.append(cleaned)
                segments.append(
                    TranscriptionSegment(
                        start=round(float(seg.start), 2),
                        end=round(float(seg.end), 2),
                        text=cleaned,
                    )
                )

        detected_lang = getattr(info, "language", None) or lang_arg or "en"
        return TranscriptionResult(
            text=" ".join(texts).strip(),
            language=str(detected_lang),
            segments=segments,
            model_name=f"faster-whisper-{self.model_size}",
            model_version=self.model_version,
        )
