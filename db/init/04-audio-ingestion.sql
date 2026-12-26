\set ON_ERROR_STOP on
BEGIN;

CREATE UNIQUE INDEX IF NOT EXISTS documents_audio_digest
    ON public.documents (tenant_id, source_sha256) WHERE source_type = 'audio';

CREATE OR REPLACE FUNCTION public.register_upload(
    job uuid, doc uuid, tenant text, uploader text, filename text, digest text, kind text,
    level integer, group_grants text[], user_grants text[]
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $$
BEGIN
    IF kind IS NULL OR kind NOT IN ('pdf', 'image', 'audio') OR NOT EXISTS (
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
    VALUES (doc, tenant, filename, digest, kind, level, uploader, 'queued')
    ON CONFLICT (doc_id) DO NOTHING;

    INSERT INTO public.ingest_jobs
        (job_id, doc_id, tenant_id, owner_id, source_name, classification, allowed_groups, allowed_users)
    VALUES (job, doc, tenant, uploader, filename, level, group_grants, user_grants);
    RETURN true;
END;
$$;
REVOKE ALL ON FUNCTION public.register_upload(
    uuid, uuid, text, text, text, text, text, integer, text[], text[]
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.register_upload(
    uuid, uuid, text, text, text, text, text, integer, text[], text[]
) TO rag_api;

COMMIT;
