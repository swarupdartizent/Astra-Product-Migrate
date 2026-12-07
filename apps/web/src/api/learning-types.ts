/**
 * Shared learning and assistants (I16: E21.F1.S2, E21.F2.S1, E21.F3.S1, E06.F3.S1, E03.F1.S3):
 * the sharing contract, shared-memory batches, project skills, the decision model, ontology
 * proposals and the blueprint assistant. Shapes follow api/routes/learning.py and
 * learning/{memory,skills,decisions,proposals,assistant}.py.
 */

import type { BlueprintValidation, DateTime, Uuid } from './types';

// ---------- Sharing contract (E21.F1.S2) ----------

export interface SharingAgreement {
  id: Uuid;
  allowed: boolean;
  reference: string;
  note: string | null;
  recorded_by: string | null;
  recorded_at: DateTime;
}

/** GET and POST /tenants/{id}/sharing-agreement. `agreement` is null until one is recorded. */
export interface SharingAgreementOut {
  agreement: SharingAgreement | null;
}

export interface SharingAgreementIn {
  allowed: boolean;
  reference: string;
  note?: string | null;
}

// ---------- Shared-memory batches ----------

/** One anonymised pattern: a subject type, an evidence pattern and the option people chose. */
export interface MemoryPattern {
  subject_type: string;
  pattern_key: string;
  kind: string;
  chosen: string;
  options: string[];
  /** Decided review items behind the pattern. */
  decisions: number;
}

export interface SampleCheck {
  clean: boolean;
  note: string | null;
  checked_by: string | null;
}

export interface SamplePattern {
  /** Index of the pattern in the batch. */
  index: number;
  pattern: MemoryPattern;
  /** null until checked. */
  check: SampleCheck | null;
}

/** sampling | promoted | rejected */
export type BatchStatus = 'sampling' | 'promoted' | 'rejected' | (string & {});

export interface MemoryBatch {
  id: Uuid;
  tenant_id: Uuid;
  status: BatchStatus;
  /** Number of patterns in the batch. */
  patterns: number;
  /** Indexes of the sampled patterns. */
  sample: number[];
  /** Sampled patterns checked so far. */
  checked: number;
  built_by: string | null;
  built_at: DateTime;
  decided_by: string | null;
  decided_at: DateTime | null;
  decision_note: string | null;
}

/** A batch with its sampled patterns (build, get, check and decide return this). */
export interface MemoryBatchDetail extends MemoryBatch {
  sample_patterns: SamplePattern[];
}

export interface MemoryBatchesOut {
  agreement: SharingAgreement | null;
  batches: MemoryBatch[];
}

export interface SampleCheckIn {
  index: number;
  clean: boolean;
  note?: string | null;
}

export interface BatchDecisionIn {
  action: 'promote' | 'reject';
  note: string;
}

/** A promoted pattern. No tenant appears. */
export interface SharedPattern {
  id: Uuid;
  subject_type: string;
  pattern_key: string;
  kind: string;
  chosen: string;
  options: string[];
  decisions: number;
  created_at: DateTime;
}

export interface SharedMemoryOut {
  patterns: SharedPattern[];
}

// ---------- Project skills (E21.F2.S1) ----------

/** draft | approved | rejected | retired */
export type SkillStatus = 'draft' | 'approved' | 'rejected' | 'retired' | (string & {});

/** Evidence from repeated corrections: people chose `chosen` instead of `suggested`. */
export interface CorrectionEvidence {
  subject_type: string;
  pattern_key: string;
  suggested: string;
  chosen: string;
  times: number;
  /** Review item ids, at most 20. */
  items: string[];
  example: string;
  agent: string | null;
}

/** Evidence from refused tool requests. */
export interface ErrorEvidence {
  agent: string;
  tool: string;
  times: number;
}

export interface Skill {
  id: Uuid;
  /** corrections | errors */
  origin: 'corrections' | 'errors' | (string & {});
  /** null: for every agent of the project. */
  agent_name: string | null;
  title: string;
  text: string;
  evidence: CorrectionEvidence | ErrorEvidence | Record<string, unknown>;
  status: SkillStatus;
  digest: string;
  created_at: DateTime;
  decided_by: string | null;
  decided_at: DateTime | null;
  decision_note: string | null;
}

export interface SkillsOut {
  skills: Skill[];
  /** Repeats needed before evidence is drafted into a skill. */
  min_repeats: number;
}

export interface SkillsDrafted {
  drafted: Skill[];
}

export interface SkillDecisionIn {
  action: 'approve' | 'reject' | 'retire';
  note: string;
  /** Edited advice, when approving. */
  text?: string | null;
}

// ---------- Decision model (E21.F3.S1) ----------

export interface DecisionItem {
  key: string;
  input: Record<string, unknown>;
}

export interface DecisionsIn {
  question: string;
  options: string[];
  pack: string;
  threshold?: number;
  items: DecisionItem[];
}

export interface DecisionAttempt {
  alias?: string;
  option?: string | null;
  confidence?: number;
  [k: string]: unknown;
}

export interface DecisionResult {
  key: string;
  cache_key: string;
  cached: boolean;
  /** answered | pending */
  status: 'answered' | 'pending' | (string & {});
  answer: string | null;
  confidence: number | null;
  /** decision | reasoning | person, or null while pending. */
  source: string | null;
  model: string | null;
  review_item_id: Uuid | null;
  attempts: DecisionAttempt[] | null;
}

export interface DecisionsOut {
  results: DecisionResult[];
  summary: { answered: number; pending: number };
}

export interface DecisionStats {
  /** Answers by source: decision, reasoning, person. */
  answered: Record<string, number>;
  pending: number;
  at: DateTime;
}

// ---------- Ontology proposals (E06.F3.S1) ----------

export type ProposalKind = 'new_concept' | 'new_property' | 'new_synonym' | 'change_definition';

/** open | accepted | rejected | released */
export type ProposalStatus = 'open' | 'accepted' | 'rejected' | 'released' | (string & {});

/** Anonymised evidence for one element: no element name is kept. */
export interface ProposalEvidence {
  kind: string;
  stream: string;
  size?: Record<string, number>;
  column_type?: string;
  null_rate?: number;
  column_types?: Record<string, number>;
  usage?: Record<string, number | boolean>;
}

export interface Proposal {
  id: Uuid;
  pack_name: string;
  base_version: string;
  kind: ProposalKind | (string & {});
  concept: string | null;
  label: string;
  definition: string;
  evidence: ProposalEvidence[];
  status: ProposalStatus;
  created_at: DateTime;
  decided_at: DateTime | null;
  decision_note: string | null;
  /** name@version once released. */
  released_in: string | null;
  /** Present on the project's own list only; curators never see it. */
  project_id?: Uuid;
}

export interface ProposalsOut {
  proposals: Proposal[];
}

export interface ProposalIn {
  pack: string;
  kind: ProposalKind;
  concept?: string | null;
  label: string;
  definition: string;
  node_ids: string[];
}

export interface ProposalDecisionIn {
  action: 'accept' | 'reject';
  note: string;
}

export interface ProposalReleaseIn {
  pack: string;
}

// ---------- Blueprint assistant (E03.F1.S3) ----------

export interface AssistantOption {
  value: string;
  label: string;
  /** Pack options only. */
  ref?: string;
  description?: string;
  standards?: string[];
}

export type AssistantAnswer = string | string[] | null;

export interface AssistantQuestion {
  /** source | target | pattern | domains | standards | patterns */
  key: string;
  question: string;
  multiple: boolean;
  options: AssistantOption[];
  answer: AssistantAnswer | undefined;
}

export interface AssistantSuggestion {
  slot: string;
  ref: string;
  reason: string;
}

export interface AssistantOut {
  questions: AssistantQuestion[];
  suggestions: AssistantSuggestion[];
  problems: string[];
  draft: Record<string, unknown> | null;
  draft_yaml: string | null;
  check: BlueprintValidation | null;
  complete: boolean;
}

export interface AssistantIn {
  answers: Record<string, string | string[]>;
}
