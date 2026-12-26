import io
import math
import os
import subprocess
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np
from pydantic import BaseModel, Field

from securerag.embeddings.assets import model_root, token_counter
from securerag.ingestion.contracts import AudioSpan, ParsedChunk, ParsedDocument

SAMPLE_RATE = 16_000
WINDOW_SECONDS = 55
OVERLAP_SECONDS = 5
EMBEDDING_TOKEN_BUDGET = 448
GROQ_TRANSCRIPTIONS = "https://api.groq.com/openai/v1/audio/transcriptions"


class AudioError(RuntimeError):
    pass


class Segment(BaseModel):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)
    text: str = Field(max_length=4000)
    avg_logprob: float | None = Field(default=None, allow_inf_nan=False)
    no_speech_prob: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)

    @property
    def confidence(self) -> float | None:
        if self.avg_logprob is None or self.no_speech_prob is None:
            return None
        return math.exp(min(0, self.avg_logprob)) * (1 - self.no_speech_prob)


class Transcript(BaseModel):
    segments: list[Segment] = Field(max_length=3000)


class Backend(Protocol):
    def transcribe(self, pcm: bytes) -> list[Segment]: ...


class LocalWhisper:
    def transcribe(self, pcm: bytes) -> list[Segment]:
        from faster_whisper import WhisperModel

        model_name = os.getenv("WHISPER_MODEL", "large-v3")
        model_dir = Path(os.getenv("WHISPER_MODEL_ROOT", ".cache/whisper")) / model_name
        required = ("config.json", "model.bin", "tokenizer.json")
        if not all((model_dir / name).is_file() for name in required):
            raise AudioError("Local Whisper weights are unavailable")
        model = WhisperModel(
            str(model_dir), device="cpu", compute_type="int8",
            cpu_threads=int(os.getenv("MODEL_THREADS", "2")), local_files_only=True,
        )
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        segments, _ = model.transcribe(samples, vad_filter=True, beam_size=1)
        return [
            Segment(
                start=item.start, end=item.end, text=item.text,
                avg_logprob=item.avg_logprob, no_speech_prob=item.no_speech_prob,
            )
            for item in segments
        ]


class GroqWhisper:
    def transcribe(self, pcm: bytes) -> list[Segment]:
        api_key = os.getenv("GROQ_API_KEY", "")
        if not api_key:
            raise AudioError("Hosted Whisper requires GROQ_API_KEY")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
            wav.writeframes(pcm)
        with httpx.Client(timeout=httpx.Timeout(90, connect=5), trust_env=False) as client:
            response = client.post(
                GROQ_TRANSCRIPTIONS,
                headers={"Authorization": f"Bearer {api_key}"},
                files={"file": ("audio.wav", buffer.getvalue(), "audio/wav")},
                data={
                    "model": os.getenv("WHISPER_GROQ_MODEL", "whisper-large-v3-turbo"),
                    "response_format": "verbose_json",
                    "timestamp_granularities[]": "segment",
                    "temperature": "0",
                },
            )
            response.raise_for_status()
        return Transcript.model_validate_json(response.content).segments


def backend() -> Backend:
    name = os.getenv("WHISPER_BACKEND", "local")
    if name == "local":
        return LocalWhisper()
    if name == "groq":
        return GroqWhisper()
    raise AudioError("Unsupported Whisper backend")


def decode(path: Path, limit: int) -> bytes:
    command = [
        os.getenv("FFMPEG_BIN", "ffmpeg"), "-nostdin", "-v", "error", "-xerror",
        "-protocol_whitelist", "pipe", "-format_whitelist", "mp3,wav,flac,ogg",
        "-i", "pipe:0", "-map", "0:a:0", "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-t", str(limit + 1), "-f", "s16le", "pipe:1",
    ]
    try:
        result = subprocess.run(
            command, input=path.read_bytes(), capture_output=True, check=True, timeout=60,
        )
    except (subprocess.SubprocessError, OSError):
        raise AudioError("Could not decode audio") from None
    if not result.stdout:
        raise AudioError("Audio contains no samples")
    if len(result.stdout) > limit * SAMPLE_RATE * 2:
        raise AudioError("Audio exceeds its duration limit")
    return result.stdout


def _parts(segment: Segment, fits: Callable[[str], bool]) -> Iterator[Segment]:
    remaining = segment.text.strip()
    while remaining and not fits(remaining):
        low, high = 1, len(remaining)
        while low < high:
            middle = (low + high + 1) // 2
            if fits(remaining[:middle]):
                low = middle
            else:
                high = middle - 1
        prefix = remaining[:low]
        boundary = max((i for i, char in enumerate(prefix) if char.isspace()), default=low)
        part = remaining[:boundary].strip()
        if not part or not fits(part):
            raise AudioError("Transcript cannot fit the embedding token budget")
        yield segment.model_copy(update={"text": part})
        remaining = remaining[boundary:].strip()
    if remaining:
        yield segment.model_copy(update={"text": remaining})


def windows(
    segments: list[Segment], duration: float, *,
    fits: Callable[[str], bool] | None = None,
) -> list[ParsedChunk]:
    def can_join(group: list[Segment], segment: Segment) -> bool:
        if segment.end - group[0].start > WINDOW_SECONDS:
            return False
        return fits is None or fits(" ".join(item.text.strip() for item in (*group, segment)))

    groups: list[list[Segment]] = []
    current: list[Segment] = []
    for segment in sorted(segments, key=lambda item: (item.start, item.end)):
        if not segment.text.strip():
            continue
        if not segment.start < segment.end <= duration + 0.25 or segment.start >= duration:
            raise AudioError("Invalid audio segment time range")
        for part in _parts(segment, fits) if fits is not None else (segment,):
            if current and not can_join(current, part):
                groups.append(current)
                last = current[-1]
                overlap = part.start - last.start <= OVERLAP_SECONDS and can_join([last], part)
                current = [last] if overlap else []
            current.append(part)
    if current:
        groups.append(current)

    chunks = []
    for group in groups:
        scores = [item.confidence for item in group]
        confidence = None if None in scores else min(score for score in scores if score is not None)
        span = AudioSpan(group[0].start, min(duration, max(item.end for item in group)), confidence)
        text = " ".join(item.text.strip() for item in group)
        chunks.append(ParsedChunk(text, "audio", None, (), audio=span))
    return chunks


def parse_audio(path: Path) -> ParsedDocument:
    limit = int(os.getenv("MAX_AUDIO_SECONDS", "300"))
    if not 1 <= limit <= 600:
        raise AudioError("MAX_AUDIO_SECONDS must be between 1 and 600")
    pcm = decode(path, limit)
    bge = token_counter(model_root() / (os.getenv("EMBED_PRIMARY") or "bge-m3") / "tokenizer.json")
    nomic = token_counter(model_root() / (os.getenv("EMBED_FALLBACK") or
                          "nomic-embed-text-v1.5") / "tokenizer.json")

    def fits(text: str) -> bool:
        return max(bge(text), nomic("search_document: " + text)) <= EMBEDDING_TOKEN_BUDGET

    chunks = windows(backend().transcribe(pcm), len(pcm) / (SAMPLE_RATE * 2), fits=fits)
    if not chunks:
        raise AudioError("Audio contains no transcribed speech")
    return ParsedDocument(chunks, [])
