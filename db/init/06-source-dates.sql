\set ON_ERROR_STOP on
BEGIN;

ALTER TABLE public.orders ADD COLUMN IF NOT EXISTS created_at
    timestamptz NOT NULL DEFAULT now();
GRANT SELECT (created_at) ON public.orders TO rag_ingest;

COMMIT;
