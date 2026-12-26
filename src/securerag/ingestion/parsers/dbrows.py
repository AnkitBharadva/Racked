import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Final
from uuid import UUID

from securerag.ingestion.contracts import ParsedChunk, RowRef, document_id, utc_source_day
from securerag.policy.access import AccessMetadata

ORDERS: Final = "orders"
ORDER_COLUMNS = ("customer", "region", "amount", "status", "canary", "internal_note")
SELECT_MAPPED_ORDERS = """
    SELECT o.id, o.customer, o.region, o.amount, o.status, o.canary, o.created_at, m.group_id
    FROM public.orders o JOIN public.region_group_map m USING (tenant_id, region)
    WHERE o.tenant_id = %s
    ORDER BY o.id
"""


@dataclass(frozen=True)
class IndexedRow:
    pk: int
    doc_id: UUID
    chunk: ParsedChunk
    acl: AccessMetadata
    fingerprint: str
    source_date: int | None


def masked_order_columns() -> frozenset[str]:
    configured = frozenset(
        name.strip() for name in os.getenv("ORDERS_MASKED_COLUMNS", "").split(",")
        if name.strip()
    )
    if configured.difference(ORDER_COLUMNS):
        raise ValueError("Unknown orders column in ORDERS_MASKED_COLUMNS")
    return configured | {"internal_note"}


def row_document_id(tenant: str, pk: int) -> UUID:
    return document_id(tenant, f"db_row:{ORDERS}:{pk}")


def parse_order(
    row: Mapping[str, object], tenant: str, masked: frozenset[str],
) -> IndexedRow:
    pk, group = row["id"], row["group_id"]
    if type(pk) is not int or not isinstance(group, str) or not group:
        raise ValueError("Order is missing its row ID or group mapping")
    ref = RowRef(ORDERS, str(pk))
    values = []
    for name in ORDER_COLUMNS:
        if name in masked or name == "internal_note":
            values.append(f"{name}=[REDACTED]")
        else:
            value = row[name]
            encoded = json.dumps(None if value is None else str(value), ensure_ascii=False)
            values.append(f"{name}={encoded}")
    text = f"{ref.locator}: {', '.join(values)}"
    acl = AccessMetadata(tenant_id=tenant, classification=2, allowed_groups=frozenset({group}))
    created = row.get("created_at")
    source_date = utc_source_day(created) if isinstance(created, datetime) else None
    fingerprint = sha256(
        json.dumps([text, acl.model_dump(mode="json"), source_date], sort_keys=True).encode(),
    ).hexdigest()
    chunk = ParsedChunk(text, "db_row", None, (), row_ref=ref)
    return IndexedRow(pk, row_document_id(tenant, pk), chunk, acl, fingerprint, source_date)
