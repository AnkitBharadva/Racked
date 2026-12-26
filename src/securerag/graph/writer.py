from redis import Redis

from securerag.graph.extraction import Extraction, entity_name
from securerag.graph.templates import Template, bind, redis_options
from securerag.policy.access import AccessMetadata


class GraphWriter:
    def __init__(self, tenant_id: str) -> None:
        self.tenant_id = tenant_id

    def _write(self, template: Template, values: dict[str, object]) -> None:
        with Redis(**redis_options()) as client:
            client.execute_command(
                "GRAPH.QUERY", f"g_{self.tenant_id}", bind(template, values), "timeout", 2000,
            )

    def delete(self, doc_id: str) -> None:
        self._write("delete_edges", {"doc_id": doc_id, "tenant_id": self.tenant_id})
        self._write("delete_nodes", {"doc_id": doc_id})

    def add(self, payload: dict[str, object], extraction: Extraction) -> None:
        acl = AccessMetadata.model_validate(payload)
        if acl.tenant_id != self.tenant_id or not (acl.allowed_groups or acl.allowed_users):
            raise ValueError("Invalid graph source access grants")
        values: dict[str, object] = {
            **acl.model_dump(mode="json"), "doc_id": str(payload["doc_id"]),
            "chunk_id": str(payload["chunk_id"]),
        }
        names = {entity_name(entity.name): entity.type for entity in extraction.entities}
        relations = [
            (entity_name(item.subject), entity_name(item.predicate), entity_name(item.object))
            for item in extraction.relations
        ]
        if "" in names or any(not verb or a not in names or b not in names
                              for a, verb, b in relations):
            raise ValueError("Unresolved graph entity")
        self._write("document", values)
        row = payload.get("row_ref")
        if isinstance(row, dict):
            self._write("row", {**values, "table": str(row["table"]), "pk": str(row["pk"])})
        for name, kind in names.items():
            self._write("mention", {**values, "name": name, "entity_type": kind})
            if isinstance(row, dict):
                self._write("row_mention", {**values, "name": name})
        for subject, predicate, object_name in relations:
            self._write("relation", {
                **values, "subject": subject, "predicate": predicate, "object": object_name,
            })
