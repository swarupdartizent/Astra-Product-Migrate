# Shared learning and assistants (I16)

This increment covers five stories. The design decisions are in
[ADR 0015](adr/0015-shared-learning-and-assistants.md).

| Story | What it does | Who may use it |
|---|---|---|
| E21.F1.S2 Shared memory | Shares anonymised patterns from a customer's decided review items. A pattern is shared only when the customer's contract allows it and a person has checked a sample of the batch. | Contract record: `tenant:update_policy`. Batches: `memory:curate` |
| E21.F2.S1 Project skills | Drafts advice from repeated corrections and refused tool requests. Agents use it only after a person approves it. | `skill:approve` |
| E21.F3.S1 Decision model | Answers high-volume questions with fixed options. Each answer is cached. Low-confidence answers escalate to the reasoning model, then to a person. | `agent:run` |
| E06.F3.S1 Ontology proposals | Proposes a change to a published domain pack, with anonymised evidence. Curators decide without seeing the customer. | Propose: `source:manage`. Decide and release: `ontology:curate` |
| E03.F1.S3 Blueprint assistant | Asks questions answered from the published packs, suggests a pack with a reason for each answer, and builds a checked draft. It saves nothing. | `blueprint:edit` |

## Shared memory

1. **Record the contract.** A customer security lead records what the customer's contract says, at
   `POST /tenants/{id}/sharing-agreement` with `allowed` and a contract reference. Every record is kept,
   and the latest one applies.
2. **Build a batch.** A curator builds one at `POST /tenants/{id}/memory-batches`.
   - The batch holds one pattern per subject type, evidence pattern and chosen option, over the customer's decided items.
   - Text is scrubbed: e-mail addresses, quoted values, numbers and identifier-like words are removed, along with
     the names of the customer, its projects and its connections.
   - A reproducible sample is picked: max(5, ⌈√n⌉) patterns, or all of them when there are fewer.
3. **Check the sample.** The curator checks every sampled pattern at `POST /memory-batches/{id}/checks`.
   A pattern marked not clean needs a note saying what is wrong.
4. **Promote or reject.** Promote only works when the contract still allows sharing and every sampled pattern is
   clean. Promoted patterns appear at `GET /shared-memory` with no tenant attached.

The database enforces the same rules in two triggers:

- `memory_promotion_guard` refuses promotion without an allowing contract and a clean, complete sample, and
  stops a decided batch from changing.
- `shared_pattern_guard` accepts shared patterns only from promoted batches.

Contract records, sample checks and shared patterns are append-only.

## Project skills

`POST /projects/{id}/skills/draft` drafts skills from two kinds of evidence:

- **Corrections.** At least 3 decided items with the same evidence pattern where people chose the same option
  instead of the suggested one. Patterns that include a compliance-critical item are skipped.
- **Errors.** At least 3 refusals of the same tool for the same agent.

Each piece of evidence is drafted once. A data SME or migration lead approves (optionally editing the text),
rejects or retires a skill.

Text is refused if:

- it tries to change guardrails, tools, limits, approvals or compliance rules, or
- the injection screen flags it.

Approved skills for the agent, or for no particular agent, are appended to the agent's instructions under a
heading that says they never change its rules. The runtime still takes tools, guardrails and limits from the
manifest alone. Each run records which skills it used (`agent_runs.skills`), and the transcript has a `skills` event.

## Decision model

`POST /projects/{id}/decisions` takes a question, 2 to 20 options, the pack version the question comes from, and
up to 100 records. Each record's cache key is the SHA-256 of the question, options, pack version and canonical input.

For each record:

1. **Cache hit.** The cached answer is returned. If the cached entry is waiting on a person and that person
   has answered, the answer is cached now.
2. **Decision model.** The gateway alias `decision` is called. Its answer is accepted at or above the threshold
   (default 0.8).
3. **Reasoning model.** Otherwise the gateway alias `reasoning` is called, under the same threshold.
4. **A person.** Otherwise a review item is raised with the models' suggestion; ask again later for the answer.

A missing or unavailable alias counts as no answer, so the record moves to the next step. Records are sent to the
model as untrusted data. The model must reply with JSON `{option, confidence}`, and any other reply is treated as
unusable.

`GET /projects/{id}/decisions/stats` counts answers by source (decision model, reasoning model or person).

## Ontology proposals

A project proposes a new concept, a new property, a new synonym or a changed definition for the latest published
version of a domain pack. The proposal needs 1 to 20 elements from the project's latest finished discovery as
evidence.

- **Evidence kept:** kind, stream, size, column types and usage. Element names are not kept.
- **Refused:** a label or definition that contains the customer's, project's, connection's or an element's name.

Curators work from `GET /ontology-proposals`, which shows no tenant or project, and accept or reject each
proposal with a note.

An accepted proposal is released by naming a published version of the same pack that is newer than the version
it was proposed against. The pack registry adds a matching rule: a new version of a domain pack can be published
only if it declares a `golden_dataset` test, so the change is proven against a golden run.

## Blueprint assistant

`POST /projects/{id}/blueprint-assistant` with `answers` asks about the source, target, kind of move, business
areas, standards and delivery patterns. The options come from the latest published packs.

Suggestions:

- Each suggestion carries its reason.
- Domain packs bring in the packs they require.
- Compliance packs are suggested by the standards they draw on.
- A standard that no pack covers is reported as a problem.

Once the source, target and kind of move are answered, the draft is checked with the same validation as the
blueprint editor. Nothing is saved: people review the draft and save it in the editor.
