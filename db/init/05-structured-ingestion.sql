\set ON_ERROR_STOP on
BEGIN;

ALTER TABLE public.orders
    ADD COLUMN IF NOT EXISTS canary varchar(80),
    ADD COLUMN IF NOT EXISTS internal_note text;

CREATE TABLE IF NOT EXISTS public.db_sync_jobs (
    job_id uuid PRIMARY KEY,
    tenant_id text NOT NULL,
    owner_id text NOT NULL,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'processing', 'ready', 'failed')),
    reason text,
    updated_rows integer NOT NULL DEFAULT 0,
    deleted_rows integer NOT NULL DEFAULT 0,
    FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users
);

CREATE TABLE IF NOT EXISTS public.orders_index_state (
    tenant_id text NOT NULL REFERENCES public.tenants,
    row_pk bigint NOT NULL,
    fingerprint text CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (tenant_id, row_pk)
);

CREATE OR REPLACE FUNCTION public.register_db_sync(job uuid, tenant text, actor text)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.users u
        WHERE u.tenant_id = tenant AND u.user_id = actor AND u.role = 'admin'
    ) THEN
        RETURN false;
    END IF;
    INSERT INTO public.db_sync_jobs (job_id, tenant_id, owner_id)
    VALUES (job, tenant, actor);
    RETURN true;
END;
$$;

REVOKE ALL ON FUNCTION public.register_db_sync(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.register_db_sync(uuid, text, text) TO rag_api;
GRANT SELECT ON public.db_sync_jobs TO rag_api;
GRANT SELECT, UPDATE ON public.db_sync_jobs TO rag_ingest;
GRANT SELECT (tenant_id, user_id, role) ON public.users TO rag_ingest;
GRANT SELECT (tenant_id, id, customer, region, amount, status, canary)
    ON public.orders TO rag_ingest;
GRANT SELECT ON public.region_group_map TO rag_ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.orders_index_state TO rag_ingest;

COMMIT;
