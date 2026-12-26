MATCH p=(a:Entity)-[:RELATED*1..2]-(b:Entity)
WHERE a.name IN $names AND b <> a AND length(p) <= $depth
  AND all(r IN relationships(p) WHERE r.tenant_id = $tenant_id AND r.doc_id IN $ready_docs
    AND r.classification <= $clearance
    AND (any(g IN r.allowed_groups WHERE g IN $groups) OR $user_id IN r.allowed_users))
RETURN [n IN nodes(p) | n.name], [r IN relationships(p) | r.chunk_id]
LIMIT 80
