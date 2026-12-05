from typing import TypedDict

from pydantic import BaseModel, Field

from securerag.auth.context import UserContext


class AccessMetadata(BaseModel):
    tenant_id: str = Field(min_length=1)
    classification: int = Field(ge=0, strict=True)
    allowed_groups: frozenset[str] = frozenset()
    allowed_users: frozenset[str] = frozenset()


class AccessScope(TypedDict):
    tenant_id: str
    clearance: int
    groups: list[str]
    user_id: str


def access_scope(user: UserContext) -> AccessScope:
    return {
        "tenant_id": user.tenant_id,
        "clearance": user.clearance,
        "groups": sorted(user.groups),
        "user_id": user.user_id,
    }


def is_visible(payload: AccessMetadata, user: UserContext) -> bool:
    scope = access_scope(user)
    return (
        payload.tenant_id == scope["tenant_id"]
        and payload.classification <= scope["clearance"]
        and (
            not payload.allowed_groups.isdisjoint(scope["groups"])
            or scope["user_id"] in payload.allowed_users
        )
    )


def to_cypher_params(user: UserContext) -> AccessScope:
    """Return parameters for Phase 9's Cypher templates."""
    return access_scope(user)
