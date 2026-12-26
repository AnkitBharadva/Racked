MERGE (:Document {doc_id: $doc_id})
MERGE (:Chunk {doc_id: $doc_id, id: $chunk_id})
