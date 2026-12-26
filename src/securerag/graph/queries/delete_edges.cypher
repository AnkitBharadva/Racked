MATCH ()-[r]->()
WHERE r.doc_id = $doc_id AND r.tenant_id = $tenant_id
DELETE r
