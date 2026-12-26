MATCH (c:DBRow {id: $chunk_id}), (e:Entity {name: $name})
MERGE (c)-[r:REFERS_TO {chunk_id: $chunk_id}]->(e)
SET r.doc_id = $doc_id, r.tenant_id = $tenant_id, r.classification = $classification,
    r.allowed_groups = $allowed_groups, r.allowed_users = $allowed_users
