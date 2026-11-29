-- Saved resume claim checks. Text only (no uploaded files). Each check expires; expired rows
-- are deleted whenever the owner's checks are read.
CREATE TABLE IF NOT EXISTS candidates (
    id uuid PRIMARY KEY,
    owner_id text NOT NULL,
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (owner_id, name)
);

CREATE TABLE IF NOT EXISTS claim_checks (
    id uuid PRIMARY KEY,
    candidate_id uuid NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    owner_id text NOT NULL,
    run_id text NOT NULL,
    resume_text text NOT NULL,
    transcript text NOT NULL,
    claims jsonb NOT NULL,
    code jsonb,
    interview_backed integer NOT NULL,
    interview_total integer NOT NULL,
    code_found integer,
    code_total integer,
    demo boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS claim_checks_owner_created ON claim_checks(owner_id, created_at DESC);
CREATE INDEX IF NOT EXISTS claim_checks_expires ON claim_checks(expires_at);
INSERT INTO schema_migrations(version) VALUES (6) ON CONFLICT DO NOTHING;
