MATCH (:Chunk)-[r:MENTIONS]->(e:Entity)
WHERE r.tenant_id = $tenant_id AND r.doc_id IN $ready_docs
    AND r.classification <= $clearance
    AND (any(g IN r.allowed_groups WHERE g IN $groups) OR $user_id IN r.allowed_users) AND e.name IN $names
RETURN DISTINCT e.name ORDER BY e.name LIMIT 30
