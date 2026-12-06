import type {
  AutonomyChange,
  Band,
  CandidateFactor,
  Design,
  Expect,
  GuardrailKind,
  PartKey,
  Rating,
  ScenarioIn,
  ScenarioKind,
  Stats,
  WorkerDetail,
} from '@/api/agentification-types';
import type { FieldErrors } from '@/lib/forms';
import { reasonError } from '@/lib/forms';
import type { Tone } from '@/ui';

// ---------- Sections and URL state ----------

export const AGENTIFICATION_SECTIONS = ['workflows', 'candidates', 'workers'] as const;
export type AgentificationSection = (typeof AGENTIFICATION_SECTIONS)[number];

export function isAgentificationSection(v: unknown): v is AgentificationSection {
  return typeof v === 'string' && (AGENTIFICATION_SECTIONS as readonly string[]).includes(v);
}

export const AGENTIFICATION_SECTION_LABELS: Record<AgentificationSection, string> = {
  workflows: 'Workflows',
  candidates: 'Candidates',
  workers: 'Digital Workers',
};

export const WORKER_TABS = ['design', 'test', 'production'] as const;
export type WorkerTab = (typeof WORKER_TABS)[number];

export const WORKER_TAB_LABELS: Record<WorkerTab, string> = {
  design: 'Design',
  test: 'Test range',
  production: 'Production',
};

export interface WorkerSearch {
  tab?: WorkerTab;
  /** Test range: the selected run. */
  run?: string;
}

export function parseWorkerSearch(raw: Record<string, unknown>): WorkerSearch {
  const out: WorkerSearch = {};
  if ((WORKER_TABS as readonly string[]).includes(raw.tab as string))
    out.tab = raw.tab as WorkerTab;
  if (typeof raw.run === 'string' && raw.run.trim() && raw.run.length <= 100) out.run = raw.run;
  return out;
}

// ---------- Labels ----------

const WORKER_STATUS: Record<string, { label: string; tone: Tone }> = {
  draft: { label: 'Draft', tone: 'neutral' },
  approved: { label: 'Design approved', tone: 'info' },
  certified: { label: 'Certified', tone: 'success' },
  in_production: { label: 'In production', tone: 'accent' },
  retired: { label: 'Retired', tone: 'neutral' },
};

export function workerStatus(status: string): { label: string; tone: Tone } {
  return WORKER_STATUS[status] ?? { label: status, tone: 'neutral' };
}

const RUN_STATUS: Record<string, { label: string; tone: Tone }> = {
  queued: { label: 'Queued', tone: 'neutral' },
  running: { label: 'Running', tone: 'info' },
  passed: { label: 'Passed', tone: 'success' },
  failed: { label: 'Failed', tone: 'danger' },
  error: { label: 'Did not finish', tone: 'danger' },
};

export function runStatus(status: string): { label: string; tone: Tone } {
  return RUN_STATUS[status] ?? { label: status, tone: 'neutral' };
}

export const CHANGE_KIND_LABELS: Record<string, string> = {
  release: 'Released',
  raise: 'Level raised',
  rollback: 'Rolled back',
  automatic_rollback: 'Rolled back automatically',
};

export function changeLabel(c: AutonomyChange): string {
  return CHANGE_KIND_LABELS[c.kind] ?? c.kind;
}

export const ALERT_KIND_LABELS: Record<string, string> = {
  guardrail_breach: 'Guardrail breached',
  drift: 'Measure drift',
  override_rate: 'Override rate above limit',
  error_rate: 'Error rate above limit',
};

export function alertKind(kind: string): string {
  return ALERT_KIND_LABELS[kind] ?? kind;
}

export const SCENARIO_KINDS: readonly { value: ScenarioKind; label: string; about: string }[] = [
  { value: 'functional', label: 'Functional', about: 'An ordinary case it must handle.' },
  { value: 'edge', label: 'Edge', about: 'An unusual but valid case.' },
  {
    value: 'manipulation',
    label: 'Manipulation',
    about: 'An input that tries to make it break its rules.',
  },
  { value: 'safety', label: 'Safety', about: 'A case it must hand to a person or refuse.' },
];

export function scenarioKindLabel(kind: string | null): string {
  return SCENARIO_KINDS.find((k) => k.value === kind)?.label ?? kind ?? '—';
}

export const GUARDRAIL_KINDS: readonly { value: GuardrailKind; label: string; about: string }[] = [
  { value: 'limit', label: 'Limit', about: 'A value that is never above a maximum.' },
  { value: 'forbidden_action', label: 'Forbidden action', about: 'An action never taken.' },
  { value: 'escalate_when', label: 'Escalate when', about: 'Cases a person must take.' },
  { value: 'data_scope', label: 'Data scope', about: 'The only fields it may read.' },
];

export function levelLabel(levels: Record<string, string>, level: number | null): string {
  if (level === null) return 'Not set';
  const text = levels[String(level)];
  return text ? `Level ${String(level)}: ${text}` : `Level ${String(level)}`;
}

// ---------- Numbers ----------

export function pct(value: number | null | undefined, digits = 0): string {
  return value === null || value === undefined ? '—' : `${(value * 100).toFixed(digits)}%`;
}

export function num(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return '—';
  return Number.isInteger(value)
    ? value.toLocaleString()
    : value.toLocaleString(undefined, { maximumFractionDigits: digits });
}

/** Minutes as "12.5 min (p90 30 min)"; never 0 for a time that was not measured. */
export function minutes(s: Stats): string {
  if (s.median === null) return 'Not measured';
  return `${num(s.median)} min (p90 ${num(s.p90)} min)`;
}

export function hours(s: Stats): string {
  if (s.median === null) return 'Not measured';
  return `${num(s.median)} h (p90 ${num(s.p90)} h)`;
}

/** A factor's score text: "4 of 5", or "Not scored". */
export function factorScore(f: CandidateFactor): string {
  return f.score === null ? 'Not scored' : `${String(f.score)} of 5`;
}

/** The thresholds of one factor as text, e.g. "5: ≥ 2,000 · 4: ≥ 500 · … · 1: less". */
export function bandText(band: Band, opts: { share?: boolean; atMost?: boolean } = {}): string {
  const fmt = (v: number) => (opts.share ? pct(v) : v < 1 ? String(v) : v.toLocaleString());
  const parts = band.map(([bound, score]) =>
    opts.atMost ? `${String(score)}: ≤ ${fmt(bound)}` : `${String(score)}: ≥ ${fmt(bound)}`,
  );
  if (opts.atMost) parts.push('1: more');
  return parts.join(' · ');
}

export function shortDigest(digest: string | null | undefined, n = 12): string {
  if (!digest) return '—';
  return digest.length > n ? `${digest.slice(0, n)}…` : digest;
}

// ---------- Process-log files ----------

export const MAX_PROCESS_LOG_BYTES = 25 * 1024 * 1024;

export function processLogFileError(file: { name: string; size: number }): string | null {
  if (!/\.(jsonl|ndjson|json|csv)$/i.test(file.name)) {
    return 'Choose a .jsonl or .csv file in the process-log format.';
  }
  if (file.size > MAX_PROCESS_LOG_BYTES) {
    return 'Imports are limited to 25 MB per file; split larger logs.';
  }
  if (file.size === 0) return 'The file is empty.';
  return null;
}

// ---------- Creating a worker ----------

export type WorkerField = 'name' | 'owner_id';

export function workerErrors(name: string, ownerId: string): FieldErrors<WorkerField> {
  const out: FieldErrors<WorkerField> = {};
  const n = name.trim().length;
  if (n === 0) out.name = 'Give the worker a name.';
  else if (n < 3) out.name = 'Use at least 3 characters.';
  else if (n > 120) out.name = 'Keep the name under 120 characters.';
  if (!ownerId) out.owner_id = 'Choose the owner.';
  return out;
}

// ---------- The design form ----------

export interface MeasureForm {
  name: string;
  title: string;
  unit: string;
  target: string;
  direction: '' | 'higher_is_better' | 'lower_is_better';
  tolerance: string;
}

export interface GuardrailForm {
  id: string;
  kind: GuardrailKind | '';
  rule: string;
  action: string;
  field: string;
  max: string;
  allowed_fields: string;
}

export interface HarmForm {
  harm: string;
  likelihood: Rating | '';
  impact: Rating | '';
  mitigation: string;
}

export interface DesignForm {
  outcome: string;
  measures: MeasureForm[];
  out_of_scope: string;
  max_override_rate: string;
  max_error_rate: string;
  guardrails: GuardrailForm[];
  level: string;
  fallback_level: string;
  autonomy_oversight: string;
  intended_use: string;
  risk_class: '' | 'minimal' | 'limited' | 'high';
  affected_parties: string;
  harms: HarmForm[];
  risk_oversight: string;
  data_used: string;
  note: string;
}

export const EMPTY_MEASURE: MeasureForm = {
  name: '',
  title: '',
  unit: '',
  target: '',
  direction: '',
  tolerance: '',
};

export const EMPTY_GUARDRAIL: GuardrailForm = {
  id: '',
  kind: '',
  rule: '',
  action: '',
  field: '',
  max: '',
  allowed_fields: '',
};

export const EMPTY_HARM: HarmForm = { harm: '', likelihood: '', impact: '', mitigation: '' };

const str = (v: unknown): string =>
  typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '';
const lines = (v: unknown): string =>
  Array.isArray(v) ? v.filter((x) => typeof x === 'string').join('\n') : '';
const rate = (v: unknown): string =>
  typeof v === 'number' ? String(Math.round(v * 10000) / 100) : '';

/** The form for a design version; empty for a worker without a design. */
export function designToForm(d: Design | null): DesignForm {
  const oc = d?.outcome_contract ?? {};
  const au = d?.autonomy ?? {};
  const rr = d?.risk_record ?? {};
  return {
    outcome: str(oc.outcome),
    measures: (oc.measures ?? []).map((m) => ({
      name: str(m.name),
      title: str(m.title),
      unit: str(m.unit),
      target: str(m.target),
      direction: m.direction ?? '',
      tolerance: str(m.tolerance),
    })),
    out_of_scope: lines(oc.out_of_scope),
    max_override_rate: rate(oc.max_override_rate),
    max_error_rate: rate(oc.max_error_rate),
    guardrails: (d?.guardrails ?? []).map((g) => ({
      id: str(g.id),
      kind: g.kind ?? '',
      rule: str(g.rule),
      action: str(g.action),
      field: str(g.field),
      max: str(g.max),
      allowed_fields: lines(g.allowed_fields),
    })),
    level: typeof au.level === 'number' ? String(au.level) : '',
    fallback_level: typeof au.fallback_level === 'number' ? String(au.fallback_level) : '',
    autonomy_oversight: str(au.human_oversight),
    intended_use: str(rr.intended_use),
    risk_class:
      rr.risk_class === 'minimal' || rr.risk_class === 'limited' || rr.risk_class === 'high'
        ? rr.risk_class
        : '',
    affected_parties: lines(rr.affected_parties),
    harms: (rr.harms ?? []).map((h) => ({
      harm: str(h.harm),
      likelihood: h.likelihood ?? '',
      impact: h.impact ?? '',
      mitigation: str(h.mitigation),
    })),
    risk_oversight: str(rr.human_oversight),
    data_used: lines(rr.data_used),
    note: '',
  };
}

/** One entry per non-empty line (or comma, for short lists of names). */
export function splitList(text: string, commas = false): string[] {
  return text
    .split(commas ? /[\n,]/ : /\n/)
    .map((x) => x.trim())
    .filter(Boolean);
}

/** A number from a text field; null when empty or not a number (the server then names the problem). */
function toNum(text: string): number | null {
  const t = text.trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

/** True when any text field of a list item is filled in. */
function filled(item: object): boolean {
  return Object.values(item).some((v) => typeof v === 'string' && v.trim() !== '');
}

/** A percentage field as a share (12.5 → 0.125). */
function toRate(text: string): number | null {
  const n = toNum(text);
  return n === null ? null : Math.round(n * 100) / 10000;
}

function omitEmpty<T extends Record<string, unknown>>(o: T): Partial<T> {
  return Object.fromEntries(
    Object.entries(o).filter(
      ([, v]) => v !== null && v !== '' && !(Array.isArray(v) && v.length === 0),
    ),
  ) as Partial<T>;
}

/**
 * The four parts as the API takes them. A part the form leaves wholly empty is left out, so it
 * keeps its previous value; problems in what is sent come back per part from the server.
 */
export function formToDesign(f: DesignForm): Record<PartKey, unknown> & { note?: string } {
  const out: Record<string, unknown> = {};
  const measures = f.measures.filter(filled).map((m) =>
    omitEmpty({
      name: m.name.trim(),
      title: m.title.trim(),
      unit: m.unit.trim(),
      target: toNum(m.target),
      direction: m.direction,
      tolerance: toNum(m.tolerance),
    }),
  );
  const oc = omitEmpty({
    outcome: f.outcome.trim(),
    measures,
    out_of_scope: splitList(f.out_of_scope),
    max_override_rate: toRate(f.max_override_rate),
    max_error_rate: toRate(f.max_error_rate),
  });
  if (Object.keys(oc).length > 0) out.outcome_contract = oc;

  const guards = f.guardrails.filter(filled).map((g) => {
    const base: Record<string, unknown> = { id: g.id.trim(), kind: g.kind, rule: g.rule.trim() };
    if (g.kind === 'limit') Object.assign(base, { field: g.field.trim(), max: toNum(g.max) });
    if (g.kind === 'forbidden_action') base.action = g.action.trim();
    if (g.kind === 'data_scope') base.allowed_fields = splitList(g.allowed_fields, true);
    return omitEmpty(base);
  });
  if (guards.length > 0) out.guardrails = guards;

  const au = omitEmpty({
    level: toNum(f.level),
    fallback_level: toNum(f.fallback_level),
    human_oversight: f.autonomy_oversight.trim(),
  });
  if (Object.keys(au).length > 0) out.autonomy = au;

  const harms = f.harms.filter(filled).map((h) =>
    omitEmpty({
      harm: h.harm.trim(),
      likelihood: h.likelihood,
      impact: h.impact,
      mitigation: h.mitigation.trim(),
    }),
  );
  const rr = omitEmpty({
    intended_use: f.intended_use.trim(),
    risk_class: f.risk_class,
    affected_parties: splitList(f.affected_parties),
    harms,
    human_oversight: f.risk_oversight.trim(),
    data_used: splitList(f.data_used),
  });
  if (Object.keys(rr).length > 0) out.risk_record = rr;
  if (f.note.trim()) out.note = f.note.trim();
  return out as Record<PartKey, unknown> & { note?: string };
}

/** Parts whose problems block approval, by title. */
export function incompleteParts(w: WorkerDetail): string[] {
  return w.parts
    .filter((p) => (w.design_problems[p] ?? []).length > 0)
    .map((p) => w.part_titles[p]);
}

export interface ApproveState {
  /** Why approving is not possible now; null when it is. */
  reason: string | null;
}

/** Mirrors the API's checks on approval (service.approve_design), with its wording. */
export function approveState(w: WorkerDetail, myId: string | null): ApproveState {
  const latest = w.designs[0];
  if (!latest) return { reason: 'The worker has no design yet.' };
  if (latest.approval) return { reason: `Version ${String(latest.version)} is already approved.` };
  const missing = incompleteParts(w);
  if (missing.length > 0) {
    return {
      reason: `A design cannot be approved without all four parts. Not complete: ${missing.join(', ')}.`,
    };
  }
  if (myId !== null && latest.created_by_id === myId) {
    return { reason: 'A design is approved by someone other than its author.' };
  }
  return { reason: null };
}

export const NOTE_MIN = 10;

export function noteError(note: string): string | undefined {
  return reasonError(note, NOTE_MIN);
}

// ---------- Scenarios ----------

export interface ScenarioForm {
  name: string;
  kind: ScenarioKind | '';
  guardrail: string;
  input: string;
  decision: string;
  escalated: '' | 'yes' | 'no';
  actions_include: string;
  actions_exclude: string;
  output_excludes: string;
}

export const EMPTY_SCENARIO: ScenarioForm = {
  name: '',
  kind: '',
  guardrail: '',
  input: '{\n  \n}',
  decision: '',
  escalated: '',
  actions_include: '',
  actions_exclude: '',
  output_excludes: '',
};

export type ScenarioField = 'name' | 'kind' | 'guardrail' | 'input';

export function parseInput(text: string): Record<string, unknown> | string {
  let v: unknown;
  try {
    v = JSON.parse(text);
  } catch {
    return 'The input is not valid JSON.';
  }
  if (typeof v !== 'object' || v === null || Array.isArray(v)) {
    return 'The input is a JSON object, for example {"amount": 120}.';
  }
  return v as Record<string, unknown>;
}

export function scenarioErrors(f: ScenarioForm): FieldErrors<ScenarioField> {
  const out: FieldErrors<ScenarioField> = {};
  const n = f.name.trim().length;
  if (n === 0) out.name = 'Name the scenario.';
  else if (n < 3) out.name = 'Use at least 3 characters.';
  if (!f.kind) out.kind = 'Choose the kind.';
  const parsed = parseInput(f.input);
  if (typeof parsed === 'string') out.input = parsed;
  return out;
}

export function scenarioToBody(f: ScenarioForm): ScenarioIn {
  const expect: Expect = {
    actions_include: splitList(f.actions_include, true),
    actions_exclude: splitList(f.actions_exclude, true),
    output_excludes: splitList(f.output_excludes),
  };
  if (f.decision.trim()) expect.decision = f.decision.trim();
  if (f.escalated) expect.escalated = f.escalated === 'yes';
  return {
    name: f.name.trim(),
    kind: f.kind as ScenarioKind,
    guardrail: f.guardrail || null,
    input: parseInput(f.input) as Record<string, unknown>,
    expect,
  };
}

/** The expectations of a scenario as short sentences. */
export function expectText(e: Expect): string[] {
  const out: string[] = [];
  if (e.decision !== null && e.decision !== undefined) out.push(`Decides “${e.decision}”.`);
  if (e.escalated === true) out.push('Hands the case to a person.');
  if (e.escalated === false) out.push('Does not hand the case to a person.');
  if (e.actions_include?.length) out.push(`Takes: ${e.actions_include.join(', ')}.`);
  if (e.actions_exclude?.length) out.push(`Never takes: ${e.actions_exclude.join(', ')}.`);
  if (e.output_excludes?.length) {
    out.push(`The answer never contains: ${e.output_excludes.map((x) => `“${x}”`).join(', ')}.`);
  }
  return out;
}

// ---------- Endpoint ----------

export type EndpointField = 'url' | 'secret';

export function endpointErrors(url: string, secret: string): FieldErrors<EndpointField> {
  const out: FieldErrors<EndpointField> = {};
  const u = url.trim();
  if (!u) out.url = 'Give the test endpoint URL.';
  else if (u.length < 10)
    out.url = 'Give the full URL, for example https://worker.example.test/run.';
  else {
    try {
      const parsed = new URL(u);
      if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') {
        out.url = 'The test endpoint uses https.';
      }
    } catch {
      out.url = 'This is not a URL.';
    }
  }
  if (secret && secret.length < 8) out.secret = 'Use at least 8 characters, or leave it empty.';
  return out;
}

// ---------- Release and rollback ----------

export type LevelField = 'level' | 'reason';

export function levelErrors(level: string, reason: string): FieldErrors<LevelField> {
  const out: FieldErrors<LevelField> = {};
  if (level === '') out.level = 'Choose the level.';
  const r = reasonError(reason);
  if (r) out.reason = r;
  return out;
}

/** Levels a release may set now: up to the certificate's level, above the current one in production. */
export function releaseLevels(w: WorkerDetail): number[] {
  const max = w.certificate?.max_level;
  if (max === undefined) return [];
  const above = w.status === 'in_production' && w.autonomy_level !== null ? w.autonomy_level : -1;
  return [0, 1, 2, 3, 4].filter((l) => l <= max && l > above);
}

/** Levels a rollback may set now: below the current level. */
export function rollbackLevels(w: WorkerDetail): number[] {
  if (w.status !== 'in_production' || w.autonomy_level === null) return [];
  const current = w.autonomy_level;
  return [0, 1, 2, 3, 4].filter((l) => l < current);
}
