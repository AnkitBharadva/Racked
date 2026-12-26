from securerag.generation.context_builder import Passage, Source
from securerag.generation.groq_client import Claim


class Citation(Source):
    source_id: str
    snippet: str


def build_citations(claims: list[Claim], evidence: dict[str, Passage]) -> list[Citation]:
    ids = dict.fromkeys(source for claim in claims for source in claim.sources)
    return [
        Citation(
            source_id=source, snippet=evidence[source].text, **evidence[source].source.model_dump(),
        )
        for source in ids
    ]
