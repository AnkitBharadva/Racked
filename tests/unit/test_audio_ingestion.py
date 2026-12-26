from subprocess import CompletedProcess
from uuid import uuid4

import httpx
import pytest

from securerag.ingestion.acl_tagger import attach_acl
from securerag.ingestion.parsers import audio
from securerag.ingestion.router import detect_source
from securerag.policy.access import AccessMetadata

pytestmark = pytest.mark.unit


def test_audio_magic_and_extension():
    assert detect_source("recording.mp3", b"ID3\x04\x00") == "audio"
    assert detect_source("recording.wav", b"RIFF\x00\x00\x00\x00WAVE") == "audio"
    assert detect_source("recording.flac", b"fLaC") == "audio"
    assert detect_source("recording.opus", b"OggS") == "audio"
    assert detect_source("recording.wav", b"RIFF\x00\x00\x00\x00AVI ") is None
    assert detect_source("recording.mp3", b"%PDF-1.7") is None


def test_decode_rejects_audio_past_the_duration_limit(monkeypatch, tmp_path):
    source = tmp_path / "source.audio"
    source.write_bytes(b"synthetic upload")
    sample_limit = audio.SAMPLE_RATE * 2
    monkeypatch.setattr(
        audio.subprocess, "run",
        lambda *args, **kwargs: CompletedProcess([], 0, stdout=b"\0" * (sample_limit + 2)),
    )
    with pytest.raises(audio.AudioError, match="duration limit"):
        audio.decode(source, 1)


def test_audio_windows_overlap_and_keep_worst_confidence():
    parts = [
        audio.Segment(start=0, end=13, text="Beginning", avg_logprob=-0.1, no_speech_prob=0),
        audio.Segment(start=51, end=53, text="Approaching boundary",
                      avg_logprob=-0.1, no_speech_prob=0),
        audio.Segment(start=55, end=60, text="Unclear speech",
                      avg_logprob=-1.2, no_speech_prob=0.4),
    ]
    chunks = audio.windows(parts, 60)
    assert len(chunks) == 2 and chunks[1].text == "Approaching boundary Unclear speech"
    acl = AccessMetadata(tenant_id="acme", classification=4, allowed_groups={"exec"})
    payload = attach_acl(
        chunks[1], 1, doc_id=uuid4(), source_name="board.mp3", source_sha256="b" * 64, acl=acl,
    )
    assert payload["audio_start"] == 51 and payload["audio_end"] == 60
    assert payload["citation_locator"] == "00:51-01:00"
    assert payload["asr_confidence"] == pytest.approx(parts[-1].confidence)
    assert payload["asr_low_confidence"] is True and payload["machine_read"] is True
    assert payload["allowed_groups"] == ["exec"] and payload["speaker"] is None


def test_audio_window_splits_by_token_budget_at_segment_boundaries():
    segments = [audio.Segment(start=0, end=12, text="first four transcript words"),
                audio.Segment(start=12, end=20, text="later evidence survives")]
    chunks = audio.windows(segments, 20, fits=lambda text: len(text.split()) <= 4)
    assert [(chunk.text, chunk.audio.locator) for chunk in chunks] == [
        ("first four transcript words", "00:00-00:12"),
        ("later evidence survives", "00:12-00:20"),
    ]


def test_single_overlong_segment_preserves_all_text_and_its_original_time_range():
    segment = audio.Segment(start=5, end=9, text="alpha beta gamma delta tail")
    chunks = audio.windows([segment], 10, fits=lambda text: len(text.split()) <= 2)
    assert [chunk.text for chunk in chunks] == ["alpha beta", "gamma delta", "tail"]
    assert {chunk.audio.locator for chunk in chunks} == {"00:05-00:09"}


def test_hosted_backend_is_opt_in_and_sends_only_reencoded_audio(monkeypatch):
    monkeypatch.delenv("WHISPER_BACKEND", raising=False)
    assert isinstance(audio.backend(), audio.LocalWhisper)
    monkeypatch.setenv("WHISPER_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-token")
    calls = []

    def reply(request):
        calls.append(request)
        return httpx.Response(200, json={
            "segments": [{"start": 0.1, "end": 0.2, "text": "spoken text"}],
        })

    client = httpx.Client
    monkeypatch.setattr(
        audio.httpx, "Client", lambda **kwargs: client(
            **kwargs, transport=httpx.MockTransport(reply),
        ),
    )
    segments = audio.backend().transcribe(b"\0" * 6400)
    request = calls[0]
    assert str(request.url) == audio.GROQ_TRANSCRIPTIONS
    assert request.headers["Authorization"] == "Bearer synthetic-token"
    assert b"RIFF" in request.content and b"verbose_json" in request.content
    assert segments[0].text == "spoken text" and segments[0].confidence is None
