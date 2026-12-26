import asyncio
import os
import sys
from unittest.mock import patch
from uuid import uuid4

import httpx
from check_pdf import token_for

from securerag.auth.context import UserContext
from securerag.embeddings.service import ModelServices
from securerag.embeddings.types import QueryVectors
from securerag.generation.groq_client import GroqClient
from securerag.generation.service import REFUSAL, AnswerService
from securerag.graph.secure_graph import SecureGraph
from securerag.retrieval.filters import MetadataFilters
from securerag.retrieval.service import RetrievalService
from securerag.vectorstore.secure_retriever import SecureRetriever


async def verify(service, tokens):
    alice = UserContext(user_id="alice", tenant_id="acme", groups=["hr"], clearance=3)
    if service == "falkordb":
        from securerag.worker.graph_jobs import mark_graph
        from securerag.worker.store import connect_ingest

        doc = str(uuid4())
        with connect_ingest() as index:
            mark_graph(index, "acme", [doc], "ready")
            try:
                graph = SecureGraph()
                with patch.object(graph, "_read", wraps=graph._read) as read:
                    assert await graph.link_query(alice, "company handbook") == []
                    assert read.call_count == 1, "FalkorDB transport was not exercised"
            finally:
                index.execute(
                    "DELETE FROM graph_sources WHERE tenant_id='acme' AND doc_id=%s", (doc,),
                )
        bob = UserContext(user_id="bob", tenant_id="acme", groups=["engineering"], clearance=2)
        vector = QueryVectors("primary", [1.0] * 1024)
        filters = MetadataFilters(document_name="hr_salaries.pdf")
        retriever = SecureRetriever()
        visible = await retriever.hybrid(alice, tokens["alice"], vector, limit=5, filters=filters)
        denied = await retriever.hybrid(bob, tokens["bob"], vector, limit=5, filters=filters)
        assert visible.hits and not visible.degraded
        assert not denied.hits and not denied.degraded
        return

    calls = 0

    def unavailable(_):
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="SYNTHETIC-CANARY-424242")

    models = ModelServices()
    with patch.object(
        models.embeddings, "embed_query", return_value=QueryVectors("primary", [1.0] * 1024),
    ), patch.object(
        models.reranker.scorer, "score", side_effect=lambda _, texts: [0.0] * len(texts),
    ):
        async with httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as http:
            answer_service = AnswerService(RetrievalService(models), GroqClient(http))
            observed = []
            for document in ("hr_salaries.pdf", "missing-salaries.pdf"):
                answer = await answer_service.answer(
                    alice, tokens["alice"], "What is Sam Rivera's salary?",
                    filters=MetadataFilters(document_name=document),
                )
                assert answer.answer == REFUSAL and not answer.claims and not answer.citations
                assert "SYNTHETIC-CANARY" not in answer.model_dump_json()
                observed.append(answer)
            assert observed[0].degraded
            if service == "qdrant":
                assert calls == 0 and observed[0] == observed[1]
            else:
                assert calls == 2, "Groq retry budget was not exercised"


def main():
    os.environ["GROQ_API_KEY"] = "fixture-key-for-test-transport"
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as client:
        tokens = {name: token_for(client, name) for name in ("alice", "bob")}
    asyncio.run(verify(sys.argv[1], tokens))
    print(f"{sys.argv[1]} outage check passed.")


if __name__ == "__main__":
    main()
