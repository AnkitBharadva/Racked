from itertools import combinations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from securerag.auth.context import UserContext
from securerag.policy.access import (
    AccessMetadata,
    is_visible,
    to_cypher_params,
)

pytestmark = pytest.mark.unit

principal_names = ["alice", "bob", "hr", "finance"]
principals = st.sampled_from([
    frozenset(subset)
    for size in range(len(principal_names) + 1)
    for subset in combinations(principal_names, size)
])
tenants = st.sampled_from(["acme", "globex"])
levels = st.integers(min_value=0, max_value=4)


@given(
    tenant=tenants,
    owner=tenants,
    level=levels,
    clearance=levels,
    groups=principals,
    group_grants=principals,
    user_grants=principals,
)
def test_visibility_rule(tenant, owner, level, clearance, groups, group_grants, user_grants):
    user = UserContext(user_id="alice", tenant_id=tenant, clearance=clearance, groups=groups)
    payload = AccessMetadata(
        tenant_id=owner,
        classification=level,
        allowed_groups=group_grants,
        allowed_users=user_grants,
    )
    expected = owner == tenant and level <= clearance and (
        bool(groups & group_grants) or "alice" in user_grants
    )
    assert is_visible(payload, user) is expected
    assert to_cypher_params(user)["groups"] == sorted(groups)


def test_missing_grants_deny_access():
    user = UserContext(user_id="alice", tenant_id="acme", clearance=3, groups={"hr"})
    assert not is_visible(AccessMetadata(tenant_id="acme", classification=1), user)
