MATCH (c:Chunk {id: $chunk_id})
MERGE (e:Entity {name: $name})
MERGE (c)-[r:MENTIONS {chunk_id: $chunk_id}]->(e)
SET r.doc_id = $doc_id, r.tenant_id = $tenant_id, r.classification = $classification,
    r.allowed_groups = $allowed_groups, r.allowed_users = $allowed_users,
    r.entity_type = $entity_type
