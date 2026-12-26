import re
from collections.abc import Awaitable, Callable

from securerag.generation.context_builder import WORDS, Passage
from securerag.generation.groq_client import Claim, Draft, GenerationUnavailable

STOP_WORDS = frozenset(
    "a an and are as at be by for from in is it of on or the to was were".split(),
)
NUMERIC = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
CITATION_MARKER = re.compile(r"\[\s*s\d+\s*\]", re.IGNORECASE)


def _numbers(text: str) -> set[str]:
    return {value.replace(",", "") for value in NUMERIC.findall(text)}


def _overlap(claim: str, passages: list[Passage]) -> bool:
    terms = set(WORDS.findall(claim.casefold())) - STOP_WORDS
    if not terms:
        return False
    words = [set(passage.words) for passage in passages]
    if any(not terms.intersection(source) for source in words):
        return False
    threshold = 0.85 if any(passage.low_confidence for passage in passages) else 0.6
    return (
        len(terms.intersection(set().union(*words))) / len(terms) >= threshold
        and _numbers(claim) <= set().union(*(_numbers(passage.text) for passage in passages))
    )


async def verify_claims(
    draft: Draft, evidence: dict[str, Passage],
    entails: Callable[[str, list[str]], Awaitable[bool]],
) -> tuple[list[Claim], bool]:
    verified: list[Claim] = []
    verified_text: set[str] = set()
    unavailable = False
    if draft.answer_unknown:
        return verified, unavailable
    for claim in draft.claims:
        normalized = " ".join(WORDS.findall(claim.text.casefold()))
        if normalized in verified_text:
            continue
        ids = list(dict.fromkeys(claim.sources))
        if any(source not in evidence for source in ids) or CITATION_MARKER.search(claim.text):
            continue
        passages = [evidence[source] for source in ids]
        if not _overlap(claim.text, passages):
            continue
        try:
            if await entails(claim.text, [passage.text for passage in passages]):
                verified.append(Claim(text=claim.text, sources=ids))
                verified_text.add(normalized)
        except GenerationUnavailable:
            unavailable = True
    return verified, unavailable
