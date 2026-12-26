MATCH (a:Entity {name: $subject}), (b:Entity {name: $object})
MERGE (a)-[r:RELATED {type: $predicate, chunk_id: $chunk_id}]->(b)
SET r.doc_id = $doc_id, r.tenant_id = $tenant_id, r.classification = $classification,
    r.allowed_groups = $allowed_groups, r.allowed_users = $allowed_users
