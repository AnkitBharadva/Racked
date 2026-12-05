\set ON_ERROR_STOP on
BEGIN;

ALTER TABLE public.users ADD COLUMN IF NOT EXISTS role text NOT NULL DEFAULT 'reader'
    CHECK (role IN ('reader', 'uploader', 'admin'));

CREATE UNIQUE INDEX IF NOT EXISTS documents_pdf_digest
    ON public.documents (tenant_id, source_sha256) WHERE source_type = 'pdf';

CREATE TABLE IF NOT EXISTS public.ingest_jobs (
    job_id uuid PRIMARY KEY,
    sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    tenant_id text NOT NULL,
    doc_id uuid NOT NULL,
    owner_id text NOT NULL,
    source_name text NOT NULL,
    classification integer NOT NULL CHECK (classification >= 0),
    allowed_groups text[] NOT NULL,
    allowed_users text[] NOT NULL,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'processing', 'ready', 'failed', 'superseded')),
    reason text,
    needs_vlm_pages integer[] NOT NULL DEFAULT '{}',
    FOREIGN KEY (tenant_id, doc_id) REFERENCES public.documents (tenant_id, doc_id),
    FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users
);
CREATE INDEX IF NOT EXISTS ingest_jobs_doc_sequence ON public.ingest_jobs (doc_id, sequence);
ALTER TABLE public.ingest_jobs ADD COLUMN IF NOT EXISTS index_started boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION public.register_pdf_upload(
    job uuid, doc uuid, tenant text, uploader text, filename text, digest text,
    level integer, group_grants text[], user_grants text[]
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.users u WHERE u.tenant_id = tenant AND u.user_id = uploader
          AND u.role IN ('uploader', 'admin') AND u.clearance >= level
    ) OR COALESCE(cardinality(group_grants) + cardinality(user_grants), 0) = 0
    OR EXISTS (
        SELECT FROM unnest(group_grants) AS grant_id
        WHERE NOT EXISTS (
            SELECT FROM public.groups g WHERE g.tenant_id = tenant AND g.group_id = grant_id
        )
    ) OR EXISTS (
        SELECT FROM unnest(user_grants) AS grant_id
        WHERE NOT EXISTS (
            SELECT FROM public.users u WHERE u.tenant_id = tenant AND u.user_id = grant_id
        )
    ) THEN
        RETURN false;
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended(doc::text, 0));
    INSERT INTO public.documents
        (doc_id, tenant_id, source_name, source_sha256, source_type, classification, owner_id, status)
    VALUES (doc, tenant, filename, digest, 'pdf', level, uploader, 'queued')
    ON CONFLICT (doc_id) DO NOTHING;

    INSERT INTO public.ingest_jobs
        (job_id, doc_id, tenant_id, owner_id, source_name, classification, allowed_groups, allowed_users)
    VALUES (job, doc, tenant, uploader, filename, level, group_grants, user_grants);
    RETURN true;
END;
$$;
REVOKE ALL ON FUNCTION public.register_pdf_upload(
    uuid, uuid, text, text, text, text, integer, text[], text[]
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.register_pdf_upload(
    uuid, uuid, text, text, text, text, integer, text[], text[]
) TO rag_api;
GRANT SELECT ON public.ingest_jobs TO rag_api;
GRANT SELECT, UPDATE ON public.ingest_jobs TO rag_ingest;

COMMIT;
