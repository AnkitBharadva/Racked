import pytest
from hypothesis import given
from hypothesis import strategies as st

from securerag.auth.context import UserContext
from securerag.policy.access import AccessMetadata, is_visible
from securerag.policy.qdrant import MAX_CLASSIFICATION, classification_blocks, qdrant_scopes

pytestmark = pytest.mark.unit

levels = st.one_of(
    st.integers(min_value=0, max_value=MAX_CLASSIFICATION),
    st.sampled_from([0, 1, 2, 3, MAX_CLASSIFICATION]),
)
tenants = st.sampled_from(["acme", "globex"])
users = st.frozensets(st.sampled_from(["alice", "eve"]))
groups = st.frozensets(st.sampled_from(["finance", "hr"]))


@given(tenants, tenants, levels, levels, users, groups, groups)
def test_token_scopes_match_visibility(tenant, owner, clearance, level, direct, memberships, acl):
    user = UserContext(
        user_id="alice", tenant_id=tenant, clearance=clearance, groups=memberships,
    )
    payload = AccessMetadata(
        tenant_id=owner, classification=level, allowed_users=direct, allowed_groups=acl,
    )
    fields = {
        "tenant_id": [owner],
        "classification_blocks": classification_blocks(payload),
        "allowed_users": list(direct),
        "allowed_groups": list(acl),
    }
    assert any(
        all(value in fields[key] for key, value in scope.items())
        for scope in qdrant_scopes(user)
    ) == is_visible(payload, user)
