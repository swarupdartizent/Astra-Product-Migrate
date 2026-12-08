# ADR 0017: Coexistence synchronisation and audit log streaming

Date: 8 Dec 2026. Status: accepted. Stories: E15.F2.S1, E01.F3.S3.

## Context

While both systems run, users work in both, so shared entities must be kept in step, under rules people name, with
every action on record. Regulated customers also want the migration covered by their own security monitoring, which
means streaming the audit log to their Splunk or Sentinel.

## Decisions

1. **Sync compares digests in the target's record shape.** Source rows pass through the entity's approved
   transformation, the same code loads use, so both sides are compared like for like. A canonical value form (numbers
   as normalised decimals, times as UTC ISO text) makes a database row and a JSON feed digest the same. The digest
   when last synchronised tells our own write coming back (skipped) from a real change. A record changed differently
   on both sides is a conflict.
2. **The first sync starts from what loads delivered,** so records the target already holds are not sent again.
3. **Change detection uses what the adapters document.** On the source, this is the entity's change column. On the
   target, it is a change feed, a new optional part of the target adapter contract (`load.changes`). Where either is
   missing, that side is Blocked with the reason. Nothing is polled by guesswork.
4. **No writes to the source.** Source connections are read-only by design (every query is checked), and no reverse
   transformation exists. Changes that would flow to the source are decided and logged as Blocked. Allowing them
   needs a source write path in the adapter contract and approved reverse code; that is a later decision.
5. **Conflicts a rule cannot settle go to a person** through the review service: `review` always, and `newest_wins`
   when the times are equal or missing. The record is left alone while it waits, and the decision triggers a sync
   that applies the chosen version.
6. **A watermark moves only past what was applied.** A failed write keeps that side's watermark, and the record is
   read again. Applied records come back as echoes and are skipped.
7. **Audit streaming is per tenant, at least once, in order.** The cursor moves after the tool accepts a batch. A row
   lock per stream keeps replicas from sending the same batch. Events carry `seq` and the chain hash, so the receiver
   can drop duplicates and check the chain.
8. **Alerts are generic security alerts.** I15's worker alerts belong to digital workers, so a new tenant-level
   `security_alerts` table holds them. Each alert is raised once per source and kind, can be acknowledged by a
   person, and resolves when the source recovers.
9. **Credentials are connector secrets, read only when needed and cached for 15 minutes.** Every vault read is an
   audit event. Reading on every tick would create an endless stream of read events.

## Consequences

- Reference-case loads and syncs to the target stay Blocked until the target vendor documents load endpoints, a
  token endpoint and a change feed.
- A delay alert cannot report the streamer's own absence; API health monitoring covers that.
