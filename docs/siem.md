# Audit log streaming to the customer's security monitoring (E01.F3.S3)

A tenant's IT security lead can stream the tenant's audit log to the customer's own security monitoring tool, so
the migration is covered by the customer's normal monitoring. Two tools are supported: **Splunk** (HTTP Event
Collector) and **Microsoft Sentinel** (Azure Monitor Logs Ingestion API through a data collection rule).

## How it works

- A stream belongs to one tenant and carries only that tenant's audit events. Platform events with no tenant are
  never streamed to a customer.
- The streamer runs inside the API process and wakes every 30 seconds. For each enabled stream it takes the stream's
  row lock (`FOR UPDATE SKIP LOCKED`, so API replicas never send the same batch twice), sends the events after the
  stream's cursor in sequence order, in batches of 500, and moves the cursor only after the tool accepted the batch.
- Delivery is **at least once and in order**. Each event carries its `seq` and its hash-chain `hash` and `prev_hash`,
  so the tool can drop duplicates and check the chain against the platform's signed anchors.
- **Delay:** with the tool reachable, an event reaches it within one tick (30 seconds) plus the send time, well under
  the five-minute limit. The stream's `lag` shows the undelivered events and the age of the oldest one.
- **Alerts:** a failed delivery raises an `export_failed` security alert at once. An undelivered event older than five
  minutes raises an `export_delayed` alert. There is one unresolved alert per stream and kind. People with tenant
  policy permission acknowledge alerts, and both alerts resolve by themselves when the stream catches up. Raising an
  alert and recovering are themselves audit events (`audit_stream.failed`, `audit_stream.recovered`).
- **Credentials:** the HEC token (Splunk) or the Entra application's client secret (Sentinel) is a tenant connector
  secret (`secret://name`), read from the vault only when there is something to send, and at most every 15 minutes.
  Every read is audited. Without the cache, each read would itself be an event to send, and the stream would never go
  idle.
- **Endpoints must use HTTPS.** Local test stacks can allow plain HTTP to a loopback address with
  `ASTRA_SIEM_ALLOW_INSECURE_LOOPBACK=true`. This setting never opens any other host and must not be set in a
  deployment.

## Starting point

When creating a stream, choose `start: now` (only new events) or `start: all` (the tenant's whole audit log, sent
oldest first; a large backlog is sent in slices of at most 20 seconds per tick so other streams are not held up).

## Splunk

- Endpoint: the HEC address, e.g. `https://splunk.example.com:8088`. The platform posts to
  `/services/collector/event` with `Authorization: Splunk <token>`.
- Optional settings: `index`, `source` (default `astra-migrate:audit`), `sourcetype` (default `astra:audit`).
- Each event is sent with `time` set to when it happened and the full audit record as `event`.

## Microsoft Sentinel

- Endpoint: the data collection endpoint's logs ingestion address, e.g.
  `https://<dce-name>.<region>.ingest.monitor.azure.com`.
- Settings:
  - `dcr_immutable_id`: the data collection rule's immutable ID (`dcr-…`).
  - `stream_name`: the rule's custom stream (`Custom-…`).
  - `entra_tenant_id` and `client_id`: the Entra application that has the *Monitoring Metrics Publisher* role on
    the rule.
  - `authority` (optional): `https://login.microsoftonline.com` by default; set another value for a sovereign cloud.
- The platform gets a token for `https://monitor.azure.com/.default` with client credentials and posts JSON arrays,
  each under 1 MB, to `/dataCollectionRules/{id}/streams/{stream}?api-version=2023-01-01`.
- The stream's columns, which the rule must declare:

  | Column | Type | Column | Type |
  |---|---|---|---|
  | TimeGenerated | datetime | TenantId | string |
  | Seq | long | ProjectId | string |
  | ActorType | string | TargetType | string |
  | ActorId | string | TargetId | string |
  | ActorName | string | Details | dynamic |
  | Action | string | TraceId | string |
  | Outcome | string | PrevHash | string |
  | Hash | string | | |

## API

| Method and path | Permission |
|---|---|
| `GET /tenants/{id}/audit-streams` | audit:read |
| `POST /tenants/{id}/audit-streams` | tenant:policy |
| `PATCH /audit-streams/{id}` (enabled, endpoint, settings, secret_ref) | tenant:policy |
| `POST /audit-streams/{id}/deliver` (send now, to check a new stream) | tenant:policy |
| `GET /tenants/{id}/security-alerts?status=unresolved\|open\|acknowledged\|resolved\|all` | audit:read |
| `POST /security-alerts/{id}/acknowledge` | tenant:policy |

## Limits

- Delivery has been tested against an HTTP collector on a loopback port that behaves like Splunk HEC, and against
  test responses shaped like Entra ID's and the Logs Ingestion API's (Sentinel). It has not yet been run against a
  real Splunk instance or Sentinel workspace.
- The streamer runs in the API process. A deployment that runs no API replica streams nothing; the delay alert is
  raised by the streamer itself, so it cannot report its own absence. Monitor the API's health as usual.
