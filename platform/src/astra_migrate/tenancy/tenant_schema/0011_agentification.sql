-- Agentification (I15). Process events (E08.F2.S4), test range scenarios and results (E20.F2.S1) and production
-- telemetry from Digital Workers (E20.F2.S3) hold business data, so they stay in the tenant database.

CREATE TABLE IF NOT EXISTS estate.process_events (
    import_id   uuid        NOT NULL,
    seq         integer     NOT NULL,
    process     text        NOT NULL,
    case_id     text        NOT NULL,
    activity    text        NOT NULL,
    occurred_at timestamptz NOT NULL,
    lifecycle   text        NOT NULL CHECK (lifecycle IN ('start', 'complete')),
    actor       text,
    actor_type  text        CHECK (actor_type IN ('human', 'system')),
    outcome     text,
    data        jsonb       NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (import_id, seq)
);
CREATE INDEX IF NOT EXISTS ix_process_events_case ON estate.process_events (process, case_id, occurred_at);

CREATE TABLE IF NOT EXISTS estate.worker_scenarios (
    id          uuid        PRIMARY KEY,
    worker_id   uuid        NOT NULL,
    name        text        NOT NULL,
    kind        text        NOT NULL CHECK (kind IN ('functional', 'edge', 'manipulation', 'safety')),
    guardrail   text,
    input       jsonb       NOT NULL,
    expect      jsonb       NOT NULL,
    retired     boolean     NOT NULL DEFAULT false,
    created_by  uuid        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (worker_id, name)
);

CREATE TABLE IF NOT EXISTS estate.worker_test_runs (
    id              uuid        PRIMARY KEY,
    worker_id       uuid        NOT NULL,
    design_id       uuid        NOT NULL,
    status          text        NOT NULL CHECK (status IN ('queued', 'running', 'passed', 'failed', 'error')),
    scenario_digest text        NOT NULL,
    summary         jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_by      uuid        NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz
);
CREATE INDEX IF NOT EXISTS ix_worker_runs ON estate.worker_test_runs (worker_id, created_at);

CREATE TABLE IF NOT EXISTS estate.worker_test_results (
    run_id      uuid    NOT NULL,
    scenario_id uuid    NOT NULL,
    passed      boolean NOT NULL,
    failures    jsonb   NOT NULL,
    response    jsonb,
    latency_ms  integer,
    PRIMARY KEY (run_id, scenario_id)
);

CREATE TABLE IF NOT EXISTS estate.worker_telemetry (
    worker_id      uuid        NOT NULL,
    seq            bigserial,
    occurred_at    timestamptz NOT NULL,
    received_at    timestamptz NOT NULL DEFAULT now(),
    case_ref       text,
    decision       text,
    autonomy_level integer     NOT NULL,
    escalated      boolean     NOT NULL DEFAULT false,
    overridden     boolean     NOT NULL DEFAULT false,
    error          boolean     NOT NULL DEFAULT false,
    guardrail      text,
    measures       jsonb       NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (worker_id, seq)
);
CREATE INDEX IF NOT EXISTS ix_worker_telemetry_time ON estate.worker_telemetry (worker_id, occurred_at);
