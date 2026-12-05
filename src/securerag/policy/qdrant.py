from securerag.auth.context import UserContext
from securerag.policy.access import AccessMetadata, access_scope

MAX_CLASSIFICATION = 2**31 - 1


def classification_blocks(payload: AccessMetadata) -> list[str]:
    level = payload.classification
    if level > MAX_CLASSIFICATION:
        raise ValueError("Classification exceeds the PostgreSQL integer range")
    return [f"{level >> power}:{power}" for power in range(32)]


def qdrant_scopes(user: UserContext) -> list[dict[str, str]]:
    scope = access_scope(user)
    end = min(scope["clearance"], MAX_CLASSIFICATION) + 1
    start = 0
    blocks = []
    for power in reversed(range(32)):
        size = 1 << power
        if start + size <= end:
            blocks.append(f"{start >> power}:{power}")
            start += size
    grants = [("allowed_users", scope["user_id"])]
    grants.extend(("allowed_groups", group) for group in scope["groups"])
    return [
        {"tenant_id": scope["tenant_id"], "classification_blocks": block, field: principal}
        for block in blocks
        for field, principal in grants
    ]


def to_qdrant_filter(scope: dict[str, str]) -> dict[str, list[dict[str, object]]]:
    return {"must": [{"key": key, "match": {"value": value}} for key, value in scope.items()]}
