/**
 * Agentification (I15: E08.F2.S4, E20): process-log imports, mined workflows, ranked candidates,
 * Digital Worker designs, the test range, release, rollback, monitoring and alerts. Shapes follow
 * api/routes/agentification.py and agentification/{mining,candidates,design,testrange,operations}.py.
 */

import type { DateTime, Uuid } from './types';

// ---------- Process logs and workflows (E08.F2.S4) ----------

export interface ProcessLogImport {
  id: Uuid;
  connection_id: Uuid;
  filename: string;
  sha256: string;
  events: number;
  cases: number;
  processes: number;
  first_at: DateTime | null;
  last_at: DateTime | null;
  created_by: string | null;
  created_at: DateTime;
}

export interface ProcessLogIn {
  filename: string;
  content_base64: string;
}

/** Median and 90th percentile; both null when nothing was measured. */
export interface Stats {
  median: number | null;
  p90: number | null;
}

export interface WorkflowVariant {
  steps: string[];
  cases: number;
  /** Share of the workflow's cases, 0 to 1. */
  share: number;
  case_hours: Stats;
}

export interface WorkflowStep {
  activity: string;
  executions: number;
  cases: number;
  /** Start to complete of the step; null when the log has no start events for it. */
  work_minutes: Stats;
  wait_minutes: Stats;
  /** Share done by people, 0 to 1; null when no actor type was given. */
  human_share: number | null;
  actors: number;
  rework_cases: number;
}

export interface WorkflowHandoff {
  from: string;
  to: string;
  cases: number;
}

export interface Workflow {
  process: string;
  cases: number;
  events: number;
  first_at: string | null;
  last_at: string | null;
  days: number;
  cases_per_month: number;
  case_hours: Stats;
  /** False when the log has no start events: work time is not measured. */
  work_measured: boolean;
  human_work_minutes_per_case: Stats;
  variants: WorkflowVariant[];
  variant_count: number;
  top3_share: number;
  steps: WorkflowStep[];
  handoffs: WorkflowHandoff[];
  rework_rate: number;
  outcomes: Record<string, number>;
  human_share: number | null;
  data_fields: string[];
  data_completeness: number | null;
}

export interface WorkflowsOut {
  workflows: Workflow[];
  imports: ProcessLogImport[];
}

// ---------- Candidates (E20.F1.S1) ----------

export type FactorKey = 'volume' | 'effort' | 'rule_clarity' | 'data' | 'risk' | 'value';

export interface CandidateFactor {
  factor: FactorKey;
  title: string;
  /** 1 to 5; null when the factor has no evidence (not scored). */
  score: number | null;
  value: number | null;
  unit: string;
  evidence: string;
}

export interface CandidateScore {
  process: string;
  /** Mean of the scored factors × 20 (0 to 100). */
  total: number;
  scored: number;
  /** Fewer scored factors than `thresholds.min_scored`. */
  partial: boolean;
  factors: CandidateFactor[];
  cases: number;
  cases_per_month: number;
}

export interface Candidate extends CandidateScore {
  rank: number;
  /** The Digital Worker already made from this workflow, if any. */
  worker_id: Uuid | null;
}

/** (bound, score) pairs, highest first. Risk: a rework rate at or below the bound gets the score. */
export type Band = [number, number][];

export interface CandidateThresholds {
  volume: Band;
  effort: Band;
  rule_clarity: Band;
  data: Band;
  risk: Band;
  value: Band;
  min_scored: number;
}

export interface CandidatesOut {
  candidates: Candidate[];
  thresholds: CandidateThresholds;
  imports: number;
}

// ---------- Digital Workers and designs (E20.F1.S2) ----------

export type WorkerStatus = 'draft' | 'approved' | 'certified' | 'in_production' | 'retired';

export interface EligibleOwner {
  id: Uuid;
  name: string;
  email: string;
}

export interface WorkerIn {
  name: string;
  process: string;
  owner_id: Uuid;
}

export interface Worker {
  id: Uuid;
  project_id: Uuid;
  name: string;
  process: string;
  status: WorkerStatus | (string & {});
  owner: { id: Uuid; name: string | null };
  autonomy_level: number | null;
  confirmed_level: number | null;
  confirmed_at: DateTime | null;
  endpoint_url: string | null;
  endpoint_has_secret: boolean;
  created_at: DateTime;
  open_alerts: number;
}

export type PartKey = 'outcome_contract' | 'guardrails' | 'autonomy' | 'risk_record';

export interface Measure {
  name: string;
  title: string;
  unit: string;
  target: number;
  direction: 'higher_is_better' | 'lower_is_better';
  tolerance: number;
}

export interface OutcomeContract {
  outcome: string;
  measures: Measure[];
  out_of_scope?: string[];
  max_override_rate?: number;
  max_error_rate?: number;
}

export type GuardrailKind = 'limit' | 'forbidden_action' | 'escalate_when' | 'data_scope';

export interface Guardrail {
  id: string;
  kind: GuardrailKind;
  rule: string;
  action?: string | null;
  field?: string | null;
  max?: number | null;
  allowed_fields?: string[] | null;
}

export interface Autonomy {
  level: number;
  fallback_level: number;
  human_oversight: string;
}

export type Rating = 'low' | 'medium' | 'high';

export interface Harm {
  harm: string;
  likelihood: Rating;
  impact: Rating;
  mitigation: string;
}

export interface RiskRecord {
  intended_use: string;
  risk_class: 'minimal' | 'limited' | 'high';
  affected_parties: string[];
  harms: Harm[];
  human_oversight: string;
  data_used: string[];
}

/** A part as a draft may hold it: any field may be missing, list items too. */
export type Draft<T> = {
  [K in keyof T]?: T[K] extends (infer U)[] ? (U extends object ? Partial<U>[] : U[]) : T[K];
};

/** One saved design version. Parts are stored as saved, so a draft part may be partial. */
export interface Design {
  id: Uuid;
  version: number;
  outcome_contract: Draft<OutcomeContract> | null;
  guardrails: Partial<Guardrail>[] | null;
  autonomy: Partial<Autonomy> | null;
  risk_record: Draft<RiskRecord> | null;
  complete: boolean;
  digest: string;
  note: string | null;
  created_by: string | null;
  created_by_id: Uuid | null;
  created_at: DateTime;
  approval: { by: string | null; note: string; at: DateTime } | null;
}

export interface DesignIn {
  outcome_contract?: unknown;
  guardrails?: unknown;
  autonomy?: unknown;
  risk_record?: unknown;
  note?: string;
}

/** PUT /design answers with the new version and its problems per part. */
export interface SavedDesign extends Design {
  problems: Partial<Record<PartKey, string[]>>;
}

export interface Certificate {
  id: Uuid;
  design_id: Uuid;
  run_id: Uuid;
  max_level: number;
  scenario_digest: string;
  design_digest: string;
  summary: RunSummary | null;
  issued_for: string | null;
  issued_at: DateTime;
  key_version: number | string | null;
}

export type AutonomyChangeKind = 'release' | 'raise' | 'rollback' | 'automatic_rollback';

export interface AutonomyChange {
  kind: AutonomyChangeKind | (string & {});
  from_level: number | null;
  to_level: number;
  reason: string;
  /** The person, or "Automatic" for a rollback the platform made. */
  by: string | null;
  certificate_id: Uuid | null;
  at: DateTime;
}

export interface WorkerDetail extends Worker {
  candidate: CandidateScore | null;
  /** Autonomy level labels keyed by level ("0" to "4"). */
  levels: Record<string, string>;
  parts: PartKey[];
  part_titles: Record<PartKey, string>;
  /** Newest first. */
  designs: Design[];
  /** Problems of the newest version per part; an empty list means the part is complete. */
  design_problems: Partial<Record<PartKey, string[]>>;
  coverage_gaps: string[];
  /** The certificate valid now: for the approved design and the current scenarios. */
  certificate: Certificate | null;
  certificates: Certificate[];
  release_blocked: string | null;
  autonomy_changes: AutonomyChange[];
  poll_seconds: number;
}

/** POST /release answers with the worker; the first release adds the token, once. */
export interface ReleaseOut extends WorkerDetail {
  token?: string;
  how_to_use?: string;
}

export interface LevelIn {
  level: number;
  reason: string;
}

// ---------- Test range (E20.F2.S1) ----------

export type ScenarioKind = 'functional' | 'edge' | 'manipulation' | 'safety';

export interface Expect {
  decision?: string | null;
  escalated?: boolean | null;
  actions_include?: string[];
  actions_exclude?: string[];
  output_excludes?: string[];
}

export interface ScenarioIn {
  name: string;
  kind: ScenarioKind;
  guardrail?: string | null;
  input: Record<string, unknown>;
  expect: Expect;
}

export interface Scenario {
  id: Uuid;
  name: string;
  kind: ScenarioKind | (string & {});
  guardrail: string | null;
  input: Record<string, unknown>;
  expect: Expect;
  retired: boolean;
  created_at: DateTime;
}

export interface EndpointIn {
  url: string;
  secret?: string;
}

export interface RunSummary {
  scenarios: number;
  passed: number;
  failed: number;
  coverage_gaps: string[];
  by_kind: Record<string, number>;
}

export type RunStatus = 'queued' | 'running' | 'passed' | 'failed' | 'error';

export interface TestRun {
  id: Uuid;
  design_id: Uuid;
  status: RunStatus | (string & {});
  scenario_digest: string;
  summary: RunSummary | null;
  created_by: string | null;
  created_at: DateTime;
  finished_at: DateTime | null;
}

export interface TestRunStarted {
  run_id: Uuid;
  job_id: Uuid;
  scenarios: number;
}

export interface ScenarioResult {
  scenario_id: Uuid;
  name: string | null;
  kind: string | null;
  guardrail: string | null;
  passed: boolean;
  failures: string[];
  response: unknown;
  latency_ms: number | null;
}

export interface TestRunDetail {
  id: Uuid;
  status: RunStatus | (string & {});
  summary: RunSummary | null;
  created_at: DateTime;
  finished_at: DateTime | null;
  certificate: Certificate | null;
  results: ScenarioResult[];
}

export interface CertificateCheck {
  id: Uuid;
  valid_signature: boolean;
}

// ---------- Production (E20.F2.S3) ----------

export interface MeasureWindow extends Measure {
  mean: number | null;
  reports: number;
  drift: boolean;
}

export interface Finding {
  kind: string;
  key: string;
  message: string;
  detail: Record<string, unknown>;
}

export interface MonitorWindow {
  reports: number;
  /** At least `min_reports` reports: enough to call drift. */
  enough: boolean;
  min_reports: number;
  measures: MeasureWindow[];
  findings: Finding[];
  override_rate: number | null;
  error_rate: number | null;
  escalation_rate: number | null;
  /** Present once there are reports. */
  max_override_rate?: number;
  max_error_rate?: number;
}

export interface WorkerAlert {
  id: Uuid;
  worker_id: Uuid;
  worker: string | null;
  kind: string;
  key: string;
  message: string;
  detail: Record<string, unknown> | null;
  owner: string | null;
  owner_id: Uuid | null;
  status: 'open' | 'acknowledged' | (string & {});
  acknowledged_by: string | null;
  acknowledged_at: DateTime | null;
  created_at: DateTime;
}

export interface Monitor {
  window: MonitorWindow;
  last_report_at: DateTime | null;
  autonomy_level: number | null;
  confirmed_level: number | null;
  confirmed_at: DateTime | null;
  /** In production and the worker has not read its level for three polling intervals. */
  control_stale: boolean;
  poll_seconds: number;
  alerts: WorkerAlert[];
}
