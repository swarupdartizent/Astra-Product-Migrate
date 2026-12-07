import type {
  DecisionItem,
  MemoryBatchDetail,
  ProposalEvidence,
  ProposalKind,
  SharingAgreement,
} from '@/api/learning-types';
import type { FieldErrors } from '@/lib/forms';
import type { Tone } from '@/ui';

// ---------- Sections and URL state ----------

/** Sections of the project's Learning tab. */
export const LEARNING_SECTIONS = ['skills', 'decisions', 'proposals'] as const;
export type LearningSection = (typeof LEARNING_SECTIONS)[number];

export function isLearningSection(v: unknown): v is LearningSection {
  return typeof v === 'string' && (LEARNING_SECTIONS as readonly string[]).includes(v);
}

export const LEARNING_SECTION_LABELS: Record<LearningSection, string> = {
  skills: 'Skills',
  decisions: 'Decision model',
  proposals: 'Ontology proposals',
};

/** Permissions that open the curation page: any one of them. */
export const CURATION_PERMISSIONS = ['ontology:curate', 'memory:curate'] as const;

/** Sections of the curation page. */
export const CURATION_SECTIONS = ['proposals', 'batches', 'shared'] as const;
export type CurationSection = (typeof CURATION_SECTIONS)[number];

export const CURATION_SECTION_LABELS: Record<CurationSection, string> = {
  proposals: 'Ontology proposals',
  batches: 'Shared-memory batches',
  shared: 'Shared memory',
};

export interface CurationSearch {
  section?: CurationSection;
  /** Batches: the selected tenant. */
  tenant?: string;
  /** Batches: the selected batch. */
  batch?: string;
  /** Proposals: the status filter. */
  status?: ProposalStatusFilter;
  /** Shared memory: the subject type filter. */
  subject?: string;
}

export const PROPOSAL_STATUS_FILTERS = ['open', 'accepted', 'released', 'rejected', 'all'] as const;
export type ProposalStatusFilter = (typeof PROPOSAL_STATUS_FILTERS)[number];

function str(v: unknown): string | undefined {
  return typeof v === 'string' && v.trim() && v.length <= 200 ? v : undefined;
}

export function parseCurationSearch(raw: Record<string, unknown>): CurationSearch {
  const out: CurationSearch = {};
  if ((CURATION_SECTIONS as readonly string[]).includes(raw.section as string)) {
    out.section = raw.section as CurationSection;
  }
  const tenant = str(raw.tenant);
  if (tenant) out.tenant = tenant;
  const batch = str(raw.batch);
  if (batch) out.batch = batch;
  if ((PROPOSAL_STATUS_FILTERS as readonly string[]).includes(raw.status as string)) {
    out.status = raw.status as ProposalStatusFilter;
  }
  const subject = str(raw.subject);
  if (subject) out.subject = subject;
  return out;
}

// ---------- Labels ----------

/** Words for a machine value: "subject_type" → "Subject type". */
export function humanize(v: string): string {
  const t = v.replace(/[_-]+/g, ' ').trim();
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : v;
}

const BATCH_STATUS: Record<string, { label: string; tone: Tone }> = {
  sampling: { label: 'Checking the sample', tone: 'info' },
  promoted: { label: 'Promoted', tone: 'success' },
  rejected: { label: 'Rejected', tone: 'neutral' },
};

export function batchStatus(status: string): { label: string; tone: Tone } {
  return BATCH_STATUS[status] ?? { label: humanize(status), tone: 'neutral' };
}

const SKILL_STATUS: Record<string, { label: string; tone: Tone }> = {
  draft: { label: 'Draft', tone: 'info' },
  approved: { label: 'Approved', tone: 'success' },
  rejected: { label: 'Rejected', tone: 'neutral' },
  retired: { label: 'Retired', tone: 'neutral' },
};

export function skillStatus(status: string): { label: string; tone: Tone } {
  return SKILL_STATUS[status] ?? { label: humanize(status), tone: 'neutral' };
}

export const SKILL_STATUSES = ['draft', 'approved', 'rejected', 'retired'] as const;

const PROPOSAL_STATUS: Record<string, { label: string; tone: Tone }> = {
  open: { label: 'Open', tone: 'info' },
  accepted: { label: 'Accepted, not released', tone: 'warning' },
  rejected: { label: 'Rejected', tone: 'neutral' },
  released: { label: 'Released', tone: 'success' },
};

export function proposalStatus(status: string): { label: string; tone: Tone } {
  return PROPOSAL_STATUS[status] ?? { label: humanize(status), tone: 'neutral' };
}

export const PROPOSAL_KINDS: readonly { value: ProposalKind; label: string; help: string }[] = [
  { value: 'new_concept', label: 'New concept', help: 'A business concept the pack lacks.' },
  {
    value: 'new_property',
    label: 'New property',
    help: 'A property of an existing concept.',
  },
  {
    value: 'new_synonym',
    label: 'New synonym',
    help: 'Another name people use for an existing concept.',
  },
  {
    value: 'change_definition',
    label: 'Change definition',
    help: 'A better definition of an existing concept.',
  },
];

export function proposalKind(kind: string): string {
  return PROPOSAL_KINDS.find((k) => k.value === kind)?.label ?? humanize(kind);
}

const SOURCES: Record<string, string> = {
  decision: 'Decision model',
  reasoning: 'Reasoning model',
  person: 'A person',
};

export function decisionSource(source: string | null): string {
  if (!source) return 'Not answered yet';
  return SOURCES[source] ?? humanize(source);
}

export function percent(v: number | null | undefined): string {
  return v === null || v === undefined ? '—' : `${String(Math.round(v * 100))}%`;
}

// ---------- Sharing contract ----------

/** True only when the latest record allows sharing. No record means sharing is off. */
export function sharingAllowed(a: SharingAgreement | null | undefined): boolean {
  return a?.allowed === true;
}

export interface AgreementForm {
  allowed: 'yes' | 'no' | '';
  reference: string;
  note: string;
}

export function agreementErrors(f: AgreementForm): FieldErrors<'allowed' | 'reference' | 'note'> {
  const e: FieldErrors<'allowed' | 'reference' | 'note'> = {};
  if (!f.allowed) e.allowed = 'Say whether the contract allows sharing.';
  const ref = f.reference.trim();
  if (ref.length < 3)
    e.reference = 'Give the contract or clause reference (at least 3 characters).';
  else if (ref.length > 200) e.reference = 'Keep the reference to 200 characters.';
  if (f.note.length > 2000) e.note = 'Keep the note to 2,000 characters.';
  return e;
}

// ---------- Notes ----------

/** The API asks for a note of at least 5 characters on every decision. */
export const MIN_NOTE = 5;

export function noteError(note: string, what = 'Say why'): string | undefined {
  const n = note.trim().length;
  if (n === 0) return `${what}. The note is recorded with the decision.`;
  if (n < MIN_NOTE) return `Write at least ${String(MIN_NOTE)} characters (${String(n)} so far).`;
  if (note.length > 2000) return 'Keep the note to 2,000 characters.';
  return undefined;
}

// ---------- Batches ----------

export interface PromoteState {
  can: boolean;
  /** Why promotion is not possible, in plain words; null when it is. */
  reason: string | null;
}

/** Mirrors the API's promotion rule so the button can say why it is unavailable. */
export function promoteState(
  b: MemoryBatchDetail,
  agreement: SharingAgreement | null | undefined,
): PromoteState {
  if (b.status !== 'sampling') return { can: false, reason: `The batch is already ${b.status}.` };
  if (!sharingAllowed(agreement)) {
    return {
      can: false,
      reason: 'The customer contract does not allow sharing (or no contract record exists).',
    };
  }
  const unchecked = b.sample_patterns.filter((p) => p.check === null).length;
  if (unchecked > 0) {
    return {
      can: false,
      reason: `${String(unchecked)} sampled pattern${unchecked === 1 ? ' is' : 's are'} not checked yet. Check every sampled pattern first.`,
    };
  }
  if (b.sample_patterns.some((p) => p.check && !p.check.clean)) {
    return {
      can: false,
      reason: 'A sampled pattern is not clean, so the batch can only be rejected.',
    };
  }
  return { can: true, reason: null };
}

// ---------- Decision model ----------

export const MAX_DECISION_ITEMS = 100;
export const DEFAULT_THRESHOLD = 0.8;

export interface DecisionForm {
  question: string;
  options: string;
  pack: string;
  threshold: string;
  records: string;
}

export type DecisionField = 'question' | 'options' | 'pack' | 'threshold' | 'items';

export function optionLines(text: string): string[] {
  return text
    .split('\n')
    .map((o) => o.trim())
    .filter(Boolean);
}

/**
 * Reads records as JSON lines. A line with exactly `key` and `input` is used as is; any other
 * JSON object is the input, keyed by its line number ("line-3").
 */
export function parseRecords(text: string): { items: DecisionItem[]; error: string | null } {
  const items: DecisionItem[] = [];
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i]?.trim() ?? '';
    if (!line) continue;
    let value: unknown;
    try {
      value = JSON.parse(line);
    } catch {
      return { items, error: `Line ${String(i + 1)} is not valid JSON.` };
    }
    if (typeof value !== 'object' || value === null || Array.isArray(value)) {
      return {
        items,
        error: `Line ${String(i + 1)} must be a JSON object, like {"field": "value"}.`,
      };
    }
    const obj = value as Record<string, unknown>;
    const keys = Object.keys(obj);
    if (
      keys.length === 2 &&
      typeof obj.key === 'string' &&
      typeof obj.input === 'object' &&
      obj.input !== null &&
      !Array.isArray(obj.input)
    ) {
      const key = obj.key.trim();
      if (!key || key.length > 200) {
        return { items, error: `Line ${String(i + 1)}: the key must be 1 to 200 characters.` };
      }
      items.push({ key, input: obj.input as Record<string, unknown> });
    } else {
      items.push({ key: `line-${String(i + 1)}`, input: obj });
    }
  }
  const seen = new Set<string>();
  for (const it of items) {
    if (seen.has(it.key)) return { items, error: `The key "${it.key}" is used twice.` };
    seen.add(it.key);
  }
  return { items, error: null };
}

export function decisionErrors(f: DecisionForm): FieldErrors<DecisionField> {
  const e: FieldErrors<DecisionField> = {};
  const q = f.question.trim();
  if (q.length < 10) e.question = 'Write the question (at least 10 characters).';
  else if (q.length > 1000) e.question = 'Keep the question to 1,000 characters.';
  const opts = optionLines(f.options);
  if (opts.length < 2) e.options = 'Give at least 2 options, one per line.';
  else if (opts.length > 20) e.options = 'Give at most 20 options.';
  else if (new Set(opts).size !== opts.length) e.options = 'Each option must be different.';
  if (f.pack.trim().length < 3) e.pack = 'Choose the pack version the question comes from.';
  const t = Number(f.threshold);
  if (f.threshold.trim() === '' || !Number.isFinite(t) || t < 0.5 || t > 1) {
    e.threshold = 'Use a number from 0.5 to 1.';
  }
  const { items, error } = parseRecords(f.records);
  if (error) e.items = error;
  else if (items.length === 0) e.items = 'Add at least one record, one JSON object per line.';
  else if (items.length > MAX_DECISION_ITEMS) {
    e.items = `Send at most ${String(MAX_DECISION_ITEMS)} records at a time (${String(items.length)} given).`;
  }
  return e;
}

// ---------- Ontology proposals ----------

export const MAX_EVIDENCE = 20;

export interface ProposalForm {
  pack: string;
  kind: ProposalKind | '';
  concept: string;
  label: string;
  definition: string;
  nodeIds: string[];
}

export type ProposalField = 'pack' | 'kind' | 'concept' | 'label' | 'definition' | 'node_ids';

export function proposalErrors(f: ProposalForm): FieldErrors<ProposalField> {
  const e: FieldErrors<ProposalField> = {};
  if (f.pack.trim().length < 3) e.pack = 'Choose the domain pack.';
  if (!f.kind) e.kind = 'Choose what kind of change it is.';
  if (f.kind && f.kind !== 'new_concept' && !f.concept.trim()) {
    e.concept = 'Name the existing concept this changes.';
  }
  const label = f.label.trim();
  if (label.length < 2) e.label = 'Give a label (at least 2 characters).';
  else if (label.length > 200) e.label = 'Keep the label to 200 characters.';
  const def = f.definition.trim();
  if (def.length < 20)
    e.definition = `Write a definition of at least 20 characters (${String(def.length)} so far).`;
  else if (def.length > 4000) e.definition = 'Keep the definition to 4,000 characters.';
  if (f.nodeIds.length < 1) e.node_ids = 'Choose at least one element from the latest discovery.';
  else if (f.nodeIds.length > MAX_EVIDENCE) {
    e.node_ids = `Choose at most ${String(MAX_EVIDENCE)} elements.`;
  }
  return e;
}

/** "rows 1,200 · columns 14" for an evidence size or usage map. */
export function describeCounts(m: Record<string, unknown> | undefined): string {
  if (!m) return '';
  return Object.entries(m)
    .map(([k, v]) =>
      typeof v === 'number'
        ? `${humanize(k).toLowerCase()} ${v.toLocaleString()}`
        : `${humanize(k).toLowerCase()} ${String(v)}`,
    )
    .join(' · ');
}

/** One evidence element in words: kind, stream, size, types and usage (never a name). */
export function evidenceText(e: ProposalEvidence): string {
  const parts = [`${humanize(e.kind)} in the ${e.stream} stream`];
  const size = describeCounts(e.size);
  if (size) parts.push(size);
  if (e.column_type) parts.push(`type ${e.column_type}`);
  if (e.null_rate !== undefined) parts.push(`${String(Math.round(e.null_rate * 100))}% empty`);
  if (e.column_types) parts.push(`columns: ${describeCounts(e.column_types)}`);
  const usage = describeCounts(e.usage);
  if (usage) parts.push(`usage: ${usage}`);
  return parts.join('; ');
}
