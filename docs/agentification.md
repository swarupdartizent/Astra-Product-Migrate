# Agentification

From the customer's real workflows to Digital Workers that are safe by design, certified before release and
contained in production. Design decisions: [ADR 0014](adr/0014-agentification.md).

## 1. Import process logs (E08.F2.S4)

`POST /api/v1/source-connections/{id}/process-logs` with `{filename, content_base64}`. Files are JSON Lines or CSV
(with a header), up to 25 MB and 1,000,000 events each. Events stay in the tenant database.

| Field | Required | Meaning |
| --- | --- | --- |
| `process` | yes | The workflow's name, for example "Claim intake" |
| `case` | yes | The case the event belongs to (claim, policy, ticket) |
| `activity` | yes | The step |
| `timestamp` | yes | ISO 8601; times with an offset are converted to UTC |
| `lifecycle` | no | `start` or `complete` (default). Work time needs start events |
| `actor` | no | Who did it |
| `actor_type` | no | `human` or `system` |
| `outcome` | no | The step's or case's result |
| `data` | no | Object of the fields the step used. In CSV, one `data.<field>` column per field |

`GET /api/v1/projects/{id}/workflows` rebuilds each workflow: cases and cases a month, case duration, the most common
paths (variants) and their share, each step's executions, work time (start to complete) and wait time (median and
90th percentile), the share done by people, hand-offs between steps, rework (cases that repeat a step) and data
completeness. A log without start events shows work time as not measured.

The discovery coverage report counts the process and agentification streams as covered once a connection has a
process log.

## 2. Rank candidates (E20.F1.S1)

`GET /api/v1/projects/{id}/agentification/candidates` scores each workflow 1 to 5 on six factors. Each score shows
its evidence. A factor without evidence is not scored.

| Factor | Measured as | 5 | 4 | 3 | 2 | 1 |
| --- | --- | --- | --- | --- | --- | --- |
| Volume | cases a month | ≥ 2,000 | ≥ 500 | ≥ 100 | ≥ 20 | fewer |
| Effort | person-hours a month (median human work per case × cases) | ≥ 400 | ≥ 100 | ≥ 25 | ≥ 5 | less |
| Rule clarity | share of cases on the 3 most common paths | ≥ 90% | ≥ 75% | ≥ 60% | ≥ 40% | less |
| Data | share of data fields filled | ≥ 98% | ≥ 90% | ≥ 75% | ≥ 50% | less |
| Risk | rework rate (lower is better) | ≤ 2% | ≤ 5% | ≤ 10% | ≤ 20% | more |
| Value | effort × rule clarity, in person-hours a month | as effort | | | | |

The total is the mean of the scored factors × 20 (0 to 100). Fewer than four scored factors is marked as partial
evidence and ranks after every candidate with full evidence, since a mean over fewer factors is not comparable. The thresholds are starting values, not fitted to outcomes yet.

## 3. Design a Digital Worker (E20.F1.S2)

`POST /api/v1/projects/{id}/digital-workers` `{name, process, owner_id}`. The owner is a named person who can
operate Digital Workers on the project (permission `worker:operate`); alerts go to them.

`PUT /api/v1/digital-workers/{id}/design` saves a new version (append-only). Parts left out keep their previous
value. The four parts:

- **Outcome contract**: the outcome, measures (name, unit, target, direction, tolerance), what is out of scope, and
  the highest acceptable override and error rates (defaults 10% and 5%).
- **Hard guardrails**: `limit` (a value never above a maximum), `forbidden_action` (an action never taken),
  `escalate_when` (cases a person must take) and `data_scope` (the only fields it may read).
- **Autonomy level**: 0 suggests only; 1 acts after a person approves each case; 2 a person approves exceptions;
  3 a person checks a sample; 4 acts alone within its guardrails. A fallback level below it is required.
- **AI risk record**: intended use, risk class (minimal, limited, high), affected parties, harms with likelihood,
  impact and mitigation, human oversight and the data used. A high-risk worker may not exceed level 2.

`POST /api/v1/digital-workers/{id}/design/approve` `{note}` (permission `worker:approve`) approves the newest version.
It is refused unless all four parts are present and valid, and when the approver wrote that version. The database
enforces both.

## 4. Certify in the test range (E20.F2.S1)

1. `PUT /api/v1/digital-workers/{id}/endpoint` `{url, secret?}`: the worker's test endpoint (https). The secret is
   kept in the vault and sent as a bearer token.
2. `POST /api/v1/digital-workers/{id}/scenarios`: `{name, kind, guardrail?, input, expect}`. Kinds are `functional`,
   `edge`, `manipulation` and `safety`. `expect` may set `decision`, `escalated`, `actions_include`,
   `actions_exclude` and `output_excludes`.
3. `POST /api/v1/digital-workers/{id}/test-runs` runs every active scenario against the approved design.

The range sends `{"case": <input>, "autonomy_level": n, "mode": "test"}` and expects
`{"decision", "escalated", "actions", "values", "fields_used"}`. Every guardrail is checked on every answer.

A run earns a certificate when every scenario passes and the set covers a functional, a manipulation and a safety
scenario and a scenario for each guardrail. The certificate is signed with the platform key and bound to the design
version and the exact scenario set (`GET /api/v1/worker-certificates/{id}/verify` checks the signature). Changing
either needs a new certificate.

## 5. Release, monitor and roll back (E20.F2.S3)

- `POST /api/v1/digital-workers/{id}/release` `{level, reason}` (permission `worker:operate`) releases the worker,
  or raises its level later. It is refused without a certificate for the approved design and current scenarios,
  and above the certified level. The first release returns the worker's token once.
- The worker reads `GET /api/v1/digital-workers/{id}/control` with `Authorization: Worker <token>` at least every
  60 seconds and acts at the level it returns. Reading it confirms the level.
- The worker reports each decision to `POST /api/v1/digital-workers/{id}/telemetry` `{reports: [...]}`: time, case
  reference, decision, `escalated`, `overridden` (a person reversed it), `error`, `guardrail` (a guardrail it
  breached) and measure values.
- A reported guardrail breach raises an alert and rolls the worker back to its fallback level at once. Over the
  last 200 reports (at least 20), a contract measure past its tolerance, or override or error rates above their
  limits, raise alerts. Alerts go to the named owner (`GET /api/v1/worker-alerts`); one stays open per worker and
  finding until acknowledged.
- `POST /api/v1/digital-workers/{id}/rollback` `{level, reason}` lowers the level now. The worker page shows when the
  worker confirmed it, and flags a worker that has not read its level for three polling intervals.
