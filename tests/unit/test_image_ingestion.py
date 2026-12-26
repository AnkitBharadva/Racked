import json
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
from PIL import Image

from securerag.ingestion.parsers import image
from securerag.worker import pdf_jobs

pytestmark = pytest.mark.unit


def test_openai_image_request_retries_transient_failure():
    requests = []

    def reply(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"caption":"A chart"}'}}],
        })

    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        client = image.VisionClient(http, "http://vlm/v1/", "test")
        assert client.ask(b"png", image.CAPTION_PROMPT) == '{"caption":"A chart"}'
    assert len(requests) == 2
    assert requests[0].url.path == "/v1/chat/completions"
    body = json.loads(requests[0].content)
    assert body["temperature"] == 0
    assert body["messages"][0]["content"][0]["image_url"]["url"] == "data:image/png;base64,cG5n"


def test_ocr_publishes_provenance_and_flags_disagreement(monkeypatch):
    def reply(request):
        content = json.loads(request.content)["messages"][0]["content"]
        result = ({"caption": "A bar chart"} if content[1]["text"] == image.CAPTION_PROMPT else {
            "blocks": [
                {"text": "Invoice INV-4827", "bbox": [100, 100, 500, 300]},
                {"text": "$1,824.50", "bbox": [100, 530, 500, 740]},
                {"text": "Missing box", "bbox": [-50, 100, 900, 200]},
            ],
        })
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    monkeypatch.setattr(image, "_words", lambda png: [
        ("Invoice", (12, 10, 24, 24)), ("INV-4827", (26, 10, 49, 24)),
        ("$1,284.50", (12, 57, 49, 69)),
    ])
    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        client = image.VisionClient(http, "http://vlm/v1", "Qwen/Qwen3-VL-2B-Instruct")
        chunks = image.parse_raster(Image.new("RGB", (100, 100)), 3, client)
    by_text = {chunk.text: chunk for chunk in chunks}
    matched = by_text["Invoice INV-4827"]
    assert matched.ocr_agreement is True and matched.ocr_engine == "qwen3vl-2b"
    assert matched.locations[0].page == 3 and matched.bbox_unit == "normalized"
    assert matched.locations[0].bbox == (0.12, 0.1, 0.49, 0.24)
    assert by_text["$1,824.50"].ocr_agreement is False
    assert by_text["Missing box"].locations[0].bbox == (0, 0, 1, 1)
    assert by_text["Missing box"].ocr_agreement is False
    assert by_text["A bar chart"].modality == "caption"


def test_tiles_cover_edges_and_limit_work():
    bounds = list(image.tiles(2000, 500))
    assert bounds[0][0] == 0 and bounds[-1][2] == 2000
    for left, right in zip(bounds, bounds[1:], strict=False):
        assert left[2] - right[0] >= image.OVERLAP
    with pytest.raises(image.VisionError, match="tile limit"):
        list(image.tiles(5000, 5000))


def test_vision_downtime_fails_closed():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503))) as http:
        client = image.VisionClient(http, "http://vlm/v1", "test")
        with pytest.raises(image.VisionError, match="rejected"):
            client.ask(b"png", image.OCR_PROMPT)


def test_worker_removes_failed_image_before_any_index_write(tmp_path, monkeypatch):
    upload = tmp_path / "upload.image"
    Image.new("RGB", (40, 40)).save(upload, format="PNG")
    job_id, doc_id = str(uuid4()), str(uuid4())
    session = MagicMock()
    conn = session.__enter__.return_value
    job = {
        "tenant_id": "acme", "classification": 2, "allowed_groups": ["finance"],
        "allowed_users": [], "owner_id": "dave", "prior_status": "queued",
        "source_name": "invoice.png", "source_sha256": "a" * 64, "sequence": 1,
    }
    conn.execute.return_value.fetchone.side_effect = [job, None]
    writer = MagicMock()
    monkeypatch.setattr(pdf_jobs, "upload_path", lambda *_: upload)
    monkeypatch.setattr(pdf_jobs, "_connect_ingest", lambda: session)
    monkeypatch.setattr(pdf_jobs, "VectorWriter", lambda: writer)
    monkeypatch.setattr(pdf_jobs, "ModelServices", MagicMock())
    monkeypatch.setenv("VLM_BASE_URL", "http://vlm/v1")
    monkeypatch.setattr(
        image.VisionClient, "ask",
        MagicMock(side_effect=image.VisionError("Vision endpoint unavailable")),
    )

    pdf_jobs.ingest_document(job_id, doc_id, "image")

    assert not upload.exists()
    assert not writer.method_calls
    statements = [call.args[0] for call in conn.execute.call_args_list]
    assert any("SET status = 'failed'" in sql for sql in statements)
    assert all("index_started = true" not in sql for sql in statements)
