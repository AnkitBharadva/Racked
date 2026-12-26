import json

import httpx
import pytest
from pydantic import ValidationError

from securerag.graph.extraction import entity_name, extract
from securerag.graph.templates import bind

pytestmark = pytest.mark.unit


def test_graph_bindings_keep_names_in_parameters():
    name = 'tag "quoted" and\\slash'
    query = bind("link", {"names": [name]})
    assert query.startswith(f"CYPHER names={json.dumps([name])} MATCH")
    assert "e.name IN $names" in query
    assert entity_name("  U.S.  ") == "united states"


def test_groq_graph_extraction_retries_and_rejects_malformed_output(monkeypatch):
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"entities":[],"relations":[],"unexpected":1}'}}],
        })

    client = httpx.Client
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(
        **kwargs, transport=httpx.MockTransport(respond),
    ))
    with pytest.raises(ValidationError):
        extract("Untrusted test chunk")
    assert len(requests) == 2
    assert requests[0]["temperature"] == 0
    assert requests[0]["response_format"]["json_schema"]["strict"] is True
