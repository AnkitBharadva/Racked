\set ON_ERROR_STOP on
BEGIN;

ALTER TABLE public.audit_log ADD COLUMN IF NOT EXISTS request_id uuid;
CREATE INDEX IF NOT EXISTS audit_log_tenant_recent
    ON public.audit_log (tenant_id, audit_id DESC);

CREATE TABLE IF NOT EXISTS public.query_windows (
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    minute timestamptz NOT NULL,
    requests integer NOT NULL CHECK (requests > 0),
    PRIMARY KEY (tenant_id, user_id),
    FOREIGN KEY (tenant_id, user_id) REFERENCES public.users ON DELETE CASCADE
);
GRANT SELECT, INSERT, UPDATE ON public.query_windows TO rag_api;

CREATE OR REPLACE FUNCTION public.read_query_audit(
    p_tenant text, p_actor text, p_user text, p_since timestamptz, p_limit integer
) RETURNS TABLE (
    request_id uuid, user_id text, query text, claim_count integer,
    degraded boolean, created_at timestamptz
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT a.request_id, a.user_id, a.query, a.claim_count, a.degraded, a.created_at
    FROM public.audit_log a
    WHERE a.tenant_id = p_tenant AND (p_user IS NULL OR a.user_id = p_user)
      AND (p_since IS NULL OR a.created_at >= p_since)
      AND EXISTS (SELECT FROM public.users u WHERE u.tenant_id = p_tenant
                  AND u.user_id = p_actor AND u.role = 'admin')
    ORDER BY a.audit_id DESC LIMIT LEAST(GREATEST(p_limit, 0), 100)
$$;
REVOKE ALL ON FUNCTION public.read_query_audit(text, text, text, timestamptz, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.read_query_audit(text, text, text, timestamptz, integer) TO rag_api;

COMMIT;
