-- Durable, owner-scoped analysis queue. Epoch seconds match the worker clock.
CREATE TABLE IF NOT EXISTS review_jobs (
    id uuid PRIMARY KEY,
    owner_id text,
    fingerprint text NOT NULL,
    version text NOT NULL,
    payload jsonb NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    demo boolean NOT NULL,
    status text NOT NULL CHECK (status IN ('queued','running','complete','partial','failed','cancelled')),
    checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb,
    events jsonb NOT NULL DEFAULT '[]'::jsonb,
    attempts integer NOT NULL DEFAULT 0,
    cache_hits integer NOT NULL DEFAULT 0,
    run_id text,
    message text NOT NULL DEFAULT '',
    lease_token text,
    lease_until double precision NOT NULL DEFAULT 0,
    created_at double precision NOT NULL,
    updated_at double precision NOT NULL,
    expires_at double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS review_jobs_queue ON review_jobs(status, lease_until, created_at);
CREATE INDEX IF NOT EXISTS review_jobs_owner ON review_jobs(owner_id, created_at DESC);
CREATE INDEX IF NOT EXISTS review_jobs_cache ON review_jobs(owner_id, fingerprint);
INSERT INTO schema_migrations(version) VALUES (7) ON CONFLICT DO NOTHING;
