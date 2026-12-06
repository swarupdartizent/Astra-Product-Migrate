# ADR 0015: Shared learning and assistants, with consent, people and the golden datasets in control

Status: accepted (I16, 6 Dec 2026)

## Context

I16 lets the platform learn across work without losing control of it. It covers five stories:

- promoting anonymised patterns to shared memory when the customer contract allows it (E21.F1.S2)
- project skills drafted from repeated corrections and errors (E21.F2.S1)
- a fast decision model with caching for high-volume, fixed-option questions (E21.F3.S1)
- ontology change proposals from projects (E06.F3.S1)
- a Blueprint Assistant that asks questions and suggests packs (E03.F1.S3)

## Decision

1. **Sharing is off until a contract says otherwise, and a person checks every batch.** Each tenant has an
   append-only record of its sharing agreement: allowed or not, the contract reference and who recorded it. With no
   record, sharing is off. A curator builds a batch from the tenant's decided review items. A pattern keeps only the
   subject type, the evidence-pattern key (already a digest), the options and the chosen option, scrubbed of
   identifiers, quoted values and numbers, and the decision count. Titles, questions and evidence are never copied.
   The batch draws a reproducible sample: at least five patterns, or the square root of the batch if that is more.
   A person marks each sampled pattern as clean or not. A batch is promoted only when every sampled pattern is
   clean and the agreement still allows sharing at that moment. Shared patterns carry no tenant reference.
2. **Skills are drafted from evidence, approved by a person, and can only add advice.** Drafts come from repeated
   corrections: at least three decided items with the same evidence pattern where people chose differently from the
   suggestion. Patterns with any compliance-critical item are skipped. Drafts also come from errors: at least three
   refused tool calls by one agent for the same tool. A data subject expert approves, edits or rejects each draft.
   Skill text that tries to change guardrails, tools, limits, approvals or compliance rules is refused, and so is
   text that the injection screen flags. Approved skills are added to the agent's instructions under a heading that
   says they never change its guardrails, tools or compliance rules. The runtime takes guardrails and tools only from
   the agent's manifest. Each agent run records the skills it used.
3. **Decisions are cached by input, question and pack version, and escalate by confidence.** The cache key is a
   digest of the question, the options, the pack reference and the input. A miss goes to the `decision` model
   alias. An answer below the confidence threshold (default 0.8), or an unavailable model, goes to the `reasoning`
   alias, and then to a person as a review item. A person's answer fills the cache when it is next asked. Cached
   answers record where they came from. The cache lives in the tenant database.
4. **Ontology proposals are anonymised on arrival; only curators decide; releases pass the golden datasets.** A
   project proposes a change and names the knowledge-graph elements behind it. The evidence keeps their kind, size,
   column types and usage, but not their names. A proposal that names the tenant, the project, a connection or any
   cited element is refused. Curators see no tenant or project. Only a curator accepts or rejects. An accepted
   proposal is released by naming a published, newer version of its domain pack. A domain pack version that
   follows a published version cannot be published unless it declares a golden-dataset test, and publishing reruns
   that test.
5. **The Blueprint Assistant is deterministic and saves nothing.** It asks for the source, the target, the business
   domains and which compliance frameworks apply, using only published packs. It suggests packs with a reason for
   each, including packs that the chosen packs require. It returns a draft blueprint that is checked against the
   blueprint schema. The draft is saved only when the person accepts it, through the normal blueprint-version call.

## Consequences

- Shared patterns are advice for curators and future skills; nothing reads them automatically yet.
- Scrubbing is conservative, and the sample check is the human safeguard; a batch with any unclean sample is
  rejected whole.
- The decision model needs model providers for the `decision` and `reasoning` aliases. Without them every miss goes
  to a person, which is slow but correct.
