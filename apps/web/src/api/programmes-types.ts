/**
 * Installed-base programmes (I12, E18): set-up, pods, programme waves, customer assignment,
 * consent and fleet scans, the Migration Complexity Index, the portfolio planner, the programme
 * view and commercial metering. Shapes follow api/routes/programmes.py and programme.py.
 */

import type { DateTime, Uuid } from './types';

export type Band = 'simple' | 'medium' | 'complex';
export const BANDS: readonly Band[] = ['simple', 'medium', 'complex'];

/** Whether the caller sees every customer (programme) or only its partners' customers. */
export type ProgrammeScope = 'programme' | 'partner';

// ---------- Programme detail (GET /programmes/{id}) ----------

export interface MciMeasureDef {
  key: string;
  label: string;
}

/** The programme's Complexity Index settings, defaults merged in (programme.config_of). */
export interface MciSettings {
  measures: MciMeasureDef[];
  weights: Record<string, number>;
  /** [low, high] per measure. */
  ranges: Record<string, [number, number]>;
  /** Upper limits: simple below `simple`, medium below `medium`, complex from `medium`. */
  bands: { simple: number; medium: number };
}

export interface Pod {
  id: Uuid;
  name: string;
  /** Customers the pod migrates at once in a wave. */
  capacity: number;
}

export interface ProgrammePartner {
  id: Uuid;
  name: string;
  pods: Pod[];
}

export interface ProgrammeWave {
  key: string;
  name: string;
  /** ISO dates. */
  start: string;
  end: string;
}

export interface ProgrammeCustomer {
  id: Uuid;
  name: string;
  partner_id: Uuid | null;
  segment: string | null;
}

export interface ProgrammeDetail {
  id: Uuid;
  name: string;
  description: string;
  source_adapter: string | null;
  target_adapter: string | null;
  blueprint_template: string | null;
  packs: string[];
  segments: string[];
  band_effort_weeks: Record<string, number>;
  mci: MciSettings;
  /** Only the partners the caller may see. */
  partners: ProgrammePartner[];
  waves: ProgrammeWave[];
  customers: ProgrammeCustomer[];
  scope: ProgrammeScope;
  /** Programme owner: set-up, pods, waves, customers and the portfolio plan. */
  can_manage: boolean;
  /** May record consent and run light scans. */
  can_scan: boolean;
}

export interface SetupIn {
  source_adapter: string | null;
  target_adapter: string | null;
  blueprint_template: string | null;
  packs: string[];
  segments: string[];
  mci_config: {
    weights: Record<string, number>;
    ranges: Record<string, [number, number]>;
    bands: { simple: number; medium: number };
  };
  band_effort_weeks: Record<Band, number>;
}

export interface PodIn {
  name: string;
  capacity: number;
}

export interface WaveIn {
  name: string;
  start: string;
  end: string;
}

export interface CustomerAssignIn {
  partner_id: Uuid | null;
  segment: string | null;
}

// ---------- Consent and fleet scans ----------

export interface Consent {
  id: Uuid;
  signatory_name: string;
  signatory_title: string;
  scope: string;
  reference: string;
  recorded_by: string | null;
  recorded_at: DateTime | null;
  active: boolean;
  revoked_at: DateTime | null;
  revoked_by: string | null;
  revoke_reason: string | null;
}

export interface ConsentIn {
  signatory_name: string;
  signatory_title: string;
  scope: string;
  reference: string;
}

export interface MciMeasureRow {
  key: string;
  label: string;
  value: number;
  low: number;
  high: number;
  normalised: number;
  weight: number;
  /** Points of the score (0–100 scale). */
  contribution: number;
}

export interface MciScore {
  score: number;
  band: Band;
  measures: MciMeasureRow[];
  bands: { simple: number; medium: number };
  formula: string;
}

export type FleetScanStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'blocked';

export interface FleetScan {
  id: Uuid;
  tenant_id: Uuid;
  status: FleetScanStatus | (string & {});
  status_detail: string | null;
  /** Raw counts: only numbers are kept. */
  measures: Record<string, number>;
  mci: MciScore | null;
  job_id: Uuid | null;
  consent_id: Uuid;
  requested_by: string | null;
  created_at: DateTime | null;
  finished_at: DateTime | null;
}

export interface FleetRow {
  customer_id: Uuid;
  customer: string;
  segment: string | null;
  partner_id: Uuid | null;
  /** An active consent exists. */
  consent: boolean;
  /** The latest succeeded scan. */
  scan: FleetScan | null;
  /** The customer's band: the contracted one, or the latest scan scored with the current weights. */
  index: FleetIndex | null;
}

/** programme.band_of: a contracted band never changes; otherwise it follows the current weights. */
export interface FleetIndex {
  band: Band;
  score: number;
  contracted: boolean;
  /** The weights version the band was scored with; null before any version is stored. */
  weights_version: number | null;
  contract_reference: string | null;
  contracted_at: DateTime | null;
}

export interface FleetSegment {
  segment: string;
  customers: number;
  mean_score: number;
  band: Band;
  bands: Record<Band, number>;
}

export interface Fleet {
  customers: FleetRow[];
  segments: FleetSegment[];
  scope: ProgrammeScope;
  /** The programme's current weights version; null while the starting weights are unchanged. */
  weights_version: number | null;
}

// ---------- Portfolio planner ----------

export interface PlanAssignment {
  customer_id: Uuid;
  customer: string;
  partner_id: Uuid;
  segment: string | null;
  band: Band;
  weeks: number;
  wave: string;
  pod_id: Uuid;
  pod: string;
}

export interface PlanConflict {
  /** Null for a programme-wide conflict (no waves). */
  customer_id: Uuid | null;
  customer: string | null;
  band?: Band;
  reason: string;
}

export interface PodRotation {
  pod_id: Uuid;
  pod: string;
  partner_id: Uuid;
  capacity: number;
  waves: { wave: string; customers: string[] }[];
}

export interface PortfolioPlan {
  number: number;
  created_at?: DateTime | null;
  /** CP-SAT status name, lower case (optimal, feasible, …), or no_waves. */
  status: string;
  assignments: PlanAssignment[];
  conflicts: PlanConflict[];
  pods: PodRotation[];
  /** Absent when the programme had no waves. */
  waves?: ProgrammeWave[];
}

// ---------- Programme view ----------

export interface ProjectGates {
  project: string;
  project_id: Uuid;
  passed: number;
  of: number;
  next_gate: string | null;
}

export interface ViewCustomer {
  customer_id: Uuid;
  customer: string;
  partner_id: Uuid | null;
  partner: string | null;
  segment: string | null;
  band: Band | null;
  score: number | null;
  /** The band is fixed by a contract and never changes. */
  band_contracted: boolean;
  scanned_at: DateTime | null;
  gates: ProjectGates[];
  open_vendor_gaps: number;
  has_gaps: boolean;
  open_breaks: number;
  last_load: { number: number; kind: string; counts: Record<string, number> | null } | null;
  open_risks: number;
  actual_hours: number;
  /** The customer's database could not be read; risks and hours are unknown. */
  unavailable?: boolean;
}

export interface ProgrammeView {
  programme: { id: Uuid; name: string };
  customers: ViewCustomer[];
  totals: {
    customers: number;
    /** Band → count, including "not scanned". */
    bands: Record<string, number>;
    open_vendor_gaps: number;
    open_breaks: number;
    open_risks: number;
  };
  scope: ProgrammeScope;
}

// ---------- Metering ----------

export interface MeteringCustomer {
  customer_id: Uuid;
  customer: string;
  segment: string | null;
  partner_id: Uuid | null;
  band: Band | null;
  score: number | null;
  /** The band is fixed by a contract and never changes. */
  band_contracted: boolean;
  gates_passed: number;
  effort_hours: number;
  elapsed_days: number | null;
  wave: string | null;
}

export interface GateEvidence {
  customer_id: Uuid;
  customer: string;
  segment: string | null;
  project: string | null;
  gate: string;
  label: string;
  passed_at: DateTime | null;
  approvers: string;
  checklist_digest: string;
  band: Band | null;
}

export interface SegmentWave {
  segment: string;
  wave: string;
  customers: number;
  effort_hours: number;
  hours_per_customer: number;
  hours_per_score_point: number;
}

export interface Metering {
  customers: MeteringCustomer[];
  gate_evidence: GateEvidence[];
  segment_waves: SegmentWave[];
  plan_number: number | null;
}

// ---------- Complexity Index versions, recalibration and contracts (I14, E18.F2.S3) ----------

export type MciVersionSource = 'starting' | 'manual' | 'recalibration';

/** One stored, append-only weights version (api/routes/programmes._version_out). */
export interface MciVersion {
  number: number;
  source: MciVersionSource | (string & {});
  /** The wave the recalibration used actual effort up to; null for other sources. */
  after_wave: string | null;
  weights: Record<string, number>;
  ranges: Record<string, [number, number]>;
  bands: { simple: number; medium: number };
  /** What a recalibration was based on (samples, blend, fit, …); partners see no customer ids. */
  basis: Record<string, unknown>;
  reason: string;
  created_by: string | null;
  created_at: DateTime | null;
}

export interface BandContract {
  customer_id: Uuid;
  customer: string;
  band: Band;
  score: number;
  weights_version: number;
  reference: string;
  contracted_by: string | null;
  contracted_at: DateTime | null;
}

export interface MciVersions {
  /** Newest first. Empty until the first change: the current weights are then the starting ones. */
  versions: MciVersion[];
  current_version: number | null;
  current: {
    weights: Record<string, number>;
    ranges: Record<string, [number, number]>;
    bands: { simple: number; medium: number };
  };
  /** Contracted bands of the customers the caller can see. */
  contracts: BandContract[];
  /** Programme owner: may recalibrate and contract bands. */
  can_manage: boolean;
}

/** A customer whose band a proposal would change; contracted ones are listed as kept. */
export interface BandChange {
  customer_id: Uuid;
  customer: string;
  from: Band;
  to: Band;
  score_from: number;
  score_to: number;
  contracted: boolean;
}

export interface RecalibrationSkipped {
  not_in_included_waves: number;
  no_scan: number;
  no_actual_effort: number;
  unreachable: number;
}

/** POST /programmes/{id}/mci/recalibration (programme.recalibration). */
export interface Recalibration {
  applied: boolean;
  after_wave: string;
  waves_included: string[];
  /** Customers whose actual effort the fit used. */
  samples: number;
  skipped: RecalibrationSkipped;
  current_version: number | null;
  current_weights: Record<string, number>;
  min_samples: number;
  /** The portfolio plan that placed customers in waves; null when none has run. */
  plan_number: number | null;
  can_apply: boolean;
  /** Why the proposal cannot be applied, when can_apply is false. */
  reason: string | null;
  // Present when can_apply is true:
  fitted_weights?: Record<string, number>;
  proposed_weights?: Record<string, number>;
  /** Share of the fitted weights in the proposal: n ÷ (n + 10). */
  blend?: number;
  intercept_hours?: number;
  fit?: { correlation_before: number | null; correlation_after: number | null };
  band_changes?: BandChange[];
  customers_used?: Uuid[];
  method?: string;
  /** The stored version, when applied. */
  version?: MciVersion;
}

export interface RecalibrationIn {
  after_wave: string;
  apply: boolean;
  reason?: string;
}

export interface BandContractOut {
  customer_id: Uuid;
  band: Band;
  score: number;
  weights_version: number;
  reference: string;
}
