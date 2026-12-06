-- Decision model cache (I16, E21.F3.S1). One answer per key: a digest of the question, its options, the pack
-- version and the input. Answers come from the decision model, the reasoning model or a person; a pending row waits
-- for a person's review decision.

CREATE TABLE IF NOT EXISTS estate.decision_cache (
    key            text        PRIMARY KEY,
    project_id     uuid        NOT NULL,
    question       text        NOT NULL,
    pack_ref       text        NOT NULL,
    input_digest   text        NOT NULL,
    status         text        NOT NULL CHECK (status IN ('answered', 'pending')),
    answer         text,
    confidence     numeric,
    source         text        CHECK (source IN ('decision', 'reasoning', 'person')),
    model          text,
    review_item_id uuid,
    attempts       jsonb       NOT NULL DEFAULT '[]'::jsonb,
    created_at     timestamptz NOT NULL DEFAULT now(),
    answered_at    timestamptz,
    CHECK (status <> 'answered' OR (answer IS NOT NULL AND source IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ix_decision_cache_project ON estate.decision_cache (project_id, created_at);
