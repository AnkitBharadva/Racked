\set ON_ERROR_STOP on
BEGIN;
CREATE TABLE IF NOT EXISTS public.graph_sources (
    tenant_id text NOT NULL REFERENCES public.tenants,
    doc_id text NOT NULL,
    graph_status text NOT NULL CHECK (graph_status IN ('pending','ready','failed','disabled')),
    PRIMARY KEY (tenant_id, doc_id)
);
GRANT SELECT ON public.graph_sources TO rag_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.graph_sources TO rag_ingest;
ALTER TABLE public.db_sync_jobs
    ADD COLUMN IF NOT EXISTS graph_status text NOT NULL DEFAULT 'disabled';
COMMIT;
