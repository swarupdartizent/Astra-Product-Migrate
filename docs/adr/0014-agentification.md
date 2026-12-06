# ADR 0014: Agentification from real workflows, with Digital Workers safe by design and certified before release

Status: accepted (I15, 6 Dec 2026)

## Context

I15 adds agentification: rebuild the customer's real workflows from their own logs (E08.F2.S4), rank the workflows
worth turning into Digital Workers (E20.F1.S1), design each worker with an outcome contract, hard guardrails, an
autonomy level and an AI risk record (E20.F1.S2), certify it in a test range (E20.F2.S1), then monitor it in
production and roll it back to a lower autonomy level (E20.F2.S3).

A Digital Worker is the customer's software. The platform does not host or run it. The platform designs it, tests it
through the worker's own endpoint, decides what autonomy it may have, and watches what it reports.

## Decision

1. **Workflows come from process logs, not from guesses.** Customers export workflow history, task or ticket logs in
   the platform's process-log format: one event per line with process, case, activity and timestamp, and optionally
   lifecycle (start or complete), actor, actor type, outcome and data fields. Events stay in the tenant database.
   Mining is deterministic: variants (the order of activities in a case), steps with volumes, work time (start to
   complete of the same activity in a case) and wait time, hand-offs, rework and data completeness. Where the log has
   no start events, work time is shown as not measured, never estimated.
2. **Candidates are scored on six factors and every score shows its evidence.** Volume, effort, rule clarity, data,
   risk and value are each scored 1 to 5 from fixed, documented thresholds over the mined figures. A factor with no
   evidence is shown as not scored and does not count; the total is the mean of the scored factors on a 0 to 100
   scale. A candidate with fewer than four scored factors is marked as partial evidence and ranks after every
   candidate with full evidence.
3. **A design has four parts and cannot be approved without all four.** Outcome contract (the outcome and measurable
   targets with tolerances), hard guardrails (limits, forbidden actions, escalation conditions, data scope), autonomy
   level (0 to 4, with a fallback level below it) and an AI risk record (intended use, risk class, affected parties,
   harms with mitigations, human oversight, data used). A high-risk worker may not exceed level 2. Design versions are
   append-only. Approval is by a second person, never the author, and the database refuses an approval of an
   incomplete design or by its author.
4. **The test range calls the worker; certificates are earned, signed and bound.** Scenarios are functional, edge,
   manipulation and safety cases with expected results. Every guardrail is checked on every scenario, and each
   guardrail needs a scenario of its own. A run that passes every scenario and covers every kind and guardrail issues
   a certificate signed with the platform's key. It is bound to the approved design version and the exact scenario
   set. Any change to either needs a new certificate. Release is refused without a certificate for the current
   approved design, and never above the certified level.
5. **Production control is pull-based, so rollback works within a minute.** At release the worker gets a token
   (shown once, stored hashed). The worker reads its autonomy level from the control endpoint at least every 60
   seconds and reports each decision to the telemetry endpoint. A rollback takes effect at the worker's next read;
   the platform records when the worker confirmed the new level. A breach of a hard guardrail rolls the worker back
   to its fallback level at once. Drift of a contract measure beyond its tolerance, and override or error rates above
   their limits, raise alerts to the worker's named owner, who must hold the operations permission on the project.

## Consequences

- The platform cannot see inside the worker. Certification proves behaviour on the scenarios, not in general; the
  scenarios are the customer's and are reviewed like any test.
- A worker that stops reading its control endpoint cannot be rolled back by the platform; the worker page shows the
  last confirmed level and when it was read, so a silent worker is visible.
- Candidate thresholds are starting values. They are not fitted to outcomes yet.
