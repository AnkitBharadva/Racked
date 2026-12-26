from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from securerag.ingestion.acl_tagger import attach_acl
from securerag.ingestion.parsers.dbrows import (
    SELECT_MAPPED_ORDERS,
    masked_order_columns,
    parse_order,
    row_document_id,
)
from securerag.worker import db_jobs

pytestmark = pytest.mark.unit

ORDER = {
    "id": 88, "customer": "Aster", "region": "finance", "amount": Decimal("12.30"),
    "status": "approved", "canary": "CANARY-ORD-88", "group_id": "finance",
}


def test_fingerprint_uses_masked_values_and_mapped_group():
    masked = frozenset({"customer"})
    first = parse_order({**ORDER, "internal_note": "private text"}, "acme", masked)
    edited = parse_order({**ORDER, "customer": "Private Name"}, "acme", masked)
    reassigned = parse_order({**ORDER, "group_id": "hr"}, "acme", masked)
    other_tenant = parse_order(ORDER, "globex", masked)

    assert first.fingerprint == edited.fingerprint
    assert first.fingerprint != reassigned.fingerprint and first.doc_id == reassigned.doc_id
    assert first.doc_id != other_tenant.doc_id
    payload = attach_acl(
        first.chunk, 0, doc_id=first.doc_id, source_name="orders",
        source_sha256=first.fingerprint, acl=first.acl,
    )
    assert payload["row_ref"] == {"table": "orders", "pk": "88"}
    assert payload["allowed_groups"] == ["finance"] and payload["allowed_users"] == []
    assert 'amount="12.30"' in first.chunk.text
    assert "customer=[REDACTED]" in first.chunk.text
    assert "internal_note=[REDACTED]" in first.chunk.text
    assert "private text" not in str(payload) and "Aster" not in str(payload)


def test_masks_are_server_configured_and_reject_unknown_columns(monkeypatch):
    monkeypatch.setenv("ORDERS_MASKED_COLUMNS", "customer, amount")
    assert masked_order_columns() == {"customer", "amount", "internal_note"}
    monkeypatch.setenv("ORDERS_MASKED_COLUMNS", "typo")
    with pytest.raises(ValueError, match="Unknown orders column"):
        masked_order_columns()


def test_changed_and_deleted_rows_are_removed_before_embedders_run(monkeypatch):
    conn = MagicMock()
    conn.execute.side_effect = [
        [ORDER], [{"row_pk": 88, "fingerprint": "previous"}, {"row_pk": 89, "fingerprint": "old"}],
        None,
    ]
    cursor = conn.cursor.return_value.__enter__.return_value
    operations = []
    cursor.executemany.side_effect = lambda *args: operations.append("pending")
    writer = MagicMock()
    writer.delete_db_rows.side_effect = lambda *args: operations.append("delete")
    models = MagicMock()

    def fail_embedding(_text):
        operations.append("embed")
        raise RuntimeError("model unavailable")

    models.embeddings.embed_documents.side_effect = fail_embedding
    monkeypatch.setattr(db_jobs, "ModelServices", lambda: models)
    monkeypatch.setattr(db_jobs, "VectorWriter", lambda: writer)
    monkeypatch.setattr(db_jobs, "mark_graph", lambda *args: None)
    monkeypatch.delenv("ORDERS_MASKED_COLUMNS", raising=False)
    monkeypatch.delenv("GRAPH_EXTRACTION", raising=False)
    with pytest.raises(RuntimeError, match="model unavailable"):
        db_jobs.replace_orders(conn, "acme")

    assert operations == ["pending", "delete", "embed"]
    assert conn.execute.call_args_list[0].args == (SELECT_MAPPED_ORDERS, ("acme",))
    writer.delete_db_rows.assert_called_once_with("acme", [
        str(row_document_id("acme", 89)), str(row_document_id("acme", 88)),
    ])
    writer.upsert.assert_not_called()
