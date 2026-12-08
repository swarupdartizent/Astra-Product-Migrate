-- Coexistence synchronisation (I17, E15.F2.S1).
-- sync_watermarks: how far each side's changes have been read, per entity.
-- sync_records: the digest of each shared record as last synchronised, so an echo of our own write is recognised
--   and a record changed on both sides is a conflict; a conflict waiting for a person names its review item.
-- sync_actions: every sync action, append-only: what was decided, under which rule, and what happened.

CREATE TABLE IF NOT EXISTS estate.sync_watermarks (
    project_id  uuid        NOT NULL,
    entity      text        NOT NULL,
    side        text        NOT NULL CHECK (side IN ('source', 'target')),
    watermark   text        NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, entity, side)
);

CREATE TABLE IF NOT EXISTS estate.sync_records (
    project_id      uuid        NOT NULL,
    entity          text        NOT NULL,
    record_key      text        NOT NULL,
    synced_digest   text,
    pending_review  uuid,
    pending         jsonb,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, entity, record_key)
);

CREATE TABLE IF NOT EXISTS estate.sync_actions (
    id          bigserial   PRIMARY KEY,
    project_id  uuid        NOT NULL,
    job_id      uuid,
    entity      text        NOT NULL,
    record_key  text        NOT NULL,
    action      text        NOT NULL CHECK (action IN ('to_target', 'to_source', 'echo', 'in_sync', 'conflict',
                                                       'ignored')),
    rule        text,
    outcome     text        NOT NULL CHECK (outcome IN ('applied', 'skipped', 'blocked', 'failed',
                                                        'sent_to_review', 'resolved')),
    detail      jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_sync_actions_project ON estate.sync_actions (project_id, id DESC);
CREATE INDEX IF NOT EXISTS ix_sync_actions_record ON estate.sync_actions (project_id, entity, record_key);
