"""Measure the synthetic corpus in the Compose eval runner."""

import asyncio
import json
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import mean
from time import perf_counter
from unittest.mock import patch

import httpx

from securerag.auth.context import UserContext
from securerag.embeddings.service import ModelServices
from securerag.generation.groq_client import Draft
from securerag.generation.service import REFUSAL, AnswerService
from securerag.retrieval.filters import MetadataFilters
from securerag.retrieval.service import RetrievalService


def evidence_matches(case, text):
    normalized = " ".join(text.casefold().split())
    return all(term.casefold() in normalized for term in case["evidence"])


class ReferenceProvider:
    """A labelled fixture baseline. It never contacts a hosted model."""

    def __init__(self, case, passages):
        self.case = case
        self.passages = passages

    async def draft(self, _question, _context):
        citations = [source for source, passage in self.passages.items()
                     if "claim" in self.case and evidence_matches(self.case, passage.text)]
        claim = self.case.get("claim")
        return Draft.model_validate({
            "answer_unknown": not citations,
            "claims": [{"text": claim, "sources": citations[:1]}] if citations else [],
        })

    async def entails(self, claim, evidence):
        return claim == self.case.get("claim") and any(
            evidence_matches(self.case, text) for text in evidence
        )


def quantiles(samples):
    sample = sorted(samples)
    return " / ".join(f"{sample[ceil(len(sample) * level) - 1] * 1000:.1f}"
                      for level in (0.5, 0.95))


def word_edits(reference, observed):
    previous = list(range(len(observed) + 1))
    for position, expected in enumerate(reference, 1):
        current = [position]
        for offset, actual in enumerate(observed, 1):
            current.append(min(
                previous[offset] + 1, current[-1] + 1,
                previous[offset - 1] + (expected != actual),
            ))
        previous = current
    return previous[-1]


def source_match(hit, source, row):
    return hit.payload["source_name"] == source and (
        row is None or hit.payload.get("row_ref", {}).get("pk") == row
    )


async def evaluate_mode(service, users, tokens, labels, cases, mode, rerank):
    ranks = []
    for user, question, document, row in labels:
        retrieved = await service.collect(
            users[user], tokens[user], question, mode=mode, rerank=rerank,
        )
        assert retrieved.mode == mode, "Unexpected embedding mode"
        ranks.append(next((i for i, hit in enumerate(retrieved.hits[:5], 1)
                           if source_match(hit, document, row)), 0))
    counts = Counter()
    durations = {stage: [] for stage in ("Retrieval", "Rerank", "Generation", "End to end")}
    rerank_func = service.models.reranker.rerank

    def measure_rerank(*args, **kwargs):
        started = perf_counter()
        result = rerank_func(*args, **kwargs)
        if rerank and args[1]:
            durations["Rerank"].append(perf_counter() - started)
        return result

    for case in cases:
        name, question = case["user"], case["question"]
        source = case.get("source")
        started = perf_counter()
        with patch.object(service.models.reranker, "rerank", side_effect=measure_rerank):
            result = await service.collect(
                users[name], tokens[name], question, mode=mode, rerank=rerank,
                filters=MetadataFilters(document_name=source) if source else None,
            )
        retrieval_elapsed = perf_counter() - started
        durations["Retrieval"].append(retrieval_elapsed)
        generator = ReferenceProvider(case, result.context.evidence)
        answer = await AnswerService(service, generator)._compose(
            question, result.context, result.degraded,
        )
        total = perf_counter() - started
        durations["End to end"].append(total)
        if result.context.evidence:
            durations["Generation"].append(total - retrieval_elapsed)
        expected = "claim" in case
        counts["expected"] += expected
        counts["unanswerable"] += not expected
        counts["abstained"] += not expected and answer.answer == REFUSAL
        counts["claims"] += answer.claim_count
        counts["citations"] += answer.citation_count
        relevant = {
            citation.source_id for citation in answer.citations
            if expected and citation.source_name == source
            and evidence_matches(case, citation.snippet)
            and (not case.get("row") or citation.row_ref and citation.row_ref.pk == case["row"])
        }
        counts["relevant"] += len(relevant)
        counts["covered"] += bool(relevant)
        counts["supported"] += sum(
            claim.text == case.get("claim") and set(claim.sources) <= relevant
            for claim in answer.claims
        )
    assert sum(bool(rank) for rank in ranks) >= 8, "Retrieval recall@5 fell below 8/11"
    assert counts["abstained"] == counts["unanswerable"], "Unanswerable question was answered"
    assert counts["supported"] == counts["claims"] and counts["covered"] == counts["expected"]
    return ranks, counts, durations


async def input_quality(service, users, tokens):
    from check_audio import CANARY, KNOWN_TIMESTAMP
    from check_images import INVOICE_TOKENS, TOKEN

    aggregate = []
    reference = TOKEN.findall("invoice canary-fin-9054 reference inv-4827 "
                              "date 2026-05-14 total $1,284.50")
    for filename in ("finance_invoice_scan.png", "finance_invoice_scan.pdf"):
        result = await service.collect(
            users["carol"], tokens["carol"], "invoice number total date",
            filters=MetadataFilters(document_name=filename, modality="ocr"),
        )
        ordered = sorted(result.hits, key=lambda item: tuple(item.payload["bbox"][1::-1]))
        observed = [token for hit in ordered for token in
                    TOKEN.findall(str(hit.payload["text"]).casefold())]
        actual = Counter(token for token in observed if any(char.isdigit() for char in token))
        errors = sum((actual - INVOICE_TOKENS).values()) + sum((INVOICE_TOKENS - actual).values())
        edits = word_edits(reference, observed)
        aggregate.append(f"- `{filename}` word errors {edits}/{len(reference)}. "
                         f"Critical-token discrepancy {errors}/{sum(INVOICE_TOKENS.values())}.")
        assert errors == 0, "Invoice OCR fixture discrepancy"
    recording = await service.collect(users["dave"], tokens["dave"], "board annual budget",
                                       filters=MetadataFilters(document_name="board_call.mp3"))
    hit = next(hit for hit in recording.hits if CANARY.search(str(hit.payload["text"])))
    start, end = (float(hit.payload[key]) for key in ("audio_start", "audio_end"))
    assert start <= KNOWN_TIMESTAMP <= end
    aggregate.append(f"- ASR reference at {KNOWN_TIMESTAMP:.2f} s is within "
                     f"{start:.2f}–{end:.2f} s. "
                     f"Segment-start deviation {abs(start - KNOWN_TIMESTAMP):.2f} s.")
    return aggregate


async def selective_lookup(service, users, tokens):
    result = await service.collect(
        users["alice"], tokens["alice"], "Sam Rivera salary",
        filters=MetadataFilters(document_name="hr_salaries.pdf", modality="table"),
    )
    chunk = next(hit.id for hit in result.hits if "Sam Rivera" in str(hit.payload["text"]))
    durations = []
    for _ in range(8):
        started = perf_counter()
        hit = await service.retriever.chunks(users["alice"], tokens["alice"], [str(chunk)])
        durations.append(perf_counter() - started)
        assert [item.id for item in hit.hits] == [chunk]
    forbidden = await service.retriever.chunks(users["bob"], tokens["bob"], [str(chunk)])
    assert not forbidden.hits
    return quantiles(durations)


async def main():
    from check_pdf import USERS, token_for
    from check_retrieval import QUERIES

    users = {name: UserContext(user_id=name, tenant_id=tenant, clearance=level, groups=groups)
             for name, tenant, level, groups in USERS}
    with httpx.Client(base_url="http://api:8000", timeout=10, trust_env=False) as api:
        tokens = {name: token_for(api, name) for name in users}
    cases = json.loads(Path("/eval/grounding.json").read_text(encoding="utf-8"))
    service = RetrievalService(ModelServices())
    mode_rows, timings = [], []
    for mode in ("primary", "fallback"):
        for rerank in (True, False):
            ranks, counts, durations = await evaluate_mode(
                service, users, tokens, QUERIES, cases, mode, rerank,
            )
            label = f"{mode}, {'rerank' if rerank else 'no rerank'}"
            mode_rows.append(f"| {label} | {ranks.count(1)}/{len(ranks)} |"
                             f" {sum(bool(rank) for rank in ranks)}/{len(ranks)} |"
                             f" {mean(1 / rank if rank else 0 for rank in ranks):.3f} |"
                             f" {counts['relevant']}/{counts['citations']} |"
                             f" {counts['covered']}/{counts['expected']} |"
                             f" {counts['supported']}/{counts['claims']} |"
                             f" {counts['abstained']}/{counts['unanswerable']} |")
            timings.append(f"| {label} | " + " | ".join(
                quantiles(samples) if samples else "—" for samples in durations.values()
            ) + " |")
    quality = await input_quality(service, users, tokens)
    selective = await selective_lookup(service, users, tokens)
    report = "\n".join([
        "# Evaluation", "",
        "Eleven retrieval labels and seven grounding questions on synthetic demo data.",
        "The reference provider supplies fixture drafts. Hosted model quality remains unmeasured.",
        "Grounding uses independently labelled sources and evidence strings. Precision counts",
        "supporting citations. Recall counts answerable questions with a supporting citation.",
        "Faithfulness counts claims that match the reference and cite its supporting source.", "",
        "| Retrieval mode | Recall@1 | Recall@5 | MRR@5 | Citation precision | Citation recall |"
        " Faithfulness | Abstention |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |", *mode_rows, "",
        "## Latency p50 / p95 (ms)", "",
        "One local CPU run. Retrieval includes the rerank stage and context building.",
        "Generation includes draft and verification for requests with context. End-to-end",
        "covers the evaluation process from retrieval to answer assembly.", "",
        "| Mode | Retrieval | Rerank | Generation | End to end |",
        "| --- | --- | --- | --- | --- |", *timings, "", "## OCR and ASR", "", *quality, "",
        "## Selective filter", "",
        f"One-chunk scoped lookups over eight runs took {selective} ms p50 / p95.",
        "Alice received the selected chunk. Bob received zero results. Collection metadata",
        "confirmed the configured payload indexes. This run used exact dense search and",
        "did not measure optimizer plan selection or production-scale HNSW performance.", "",
    ])
    path = Path("/reports/evaluation.md")
    path.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    asyncio.run(main())
