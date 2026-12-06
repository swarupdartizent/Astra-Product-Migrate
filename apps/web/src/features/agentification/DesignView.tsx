import { CircleCheck, Plus, Trash } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useApproveDesign, useSaveDesign } from '@/api/agentification';
import type { Design, PartKey, WorkerDetail } from '@/api/agentification-types';
import { useMe } from '@/api/queries';
import { FormDialog } from '@/app/FormDialog';
import { FormError } from '@/app/FormError';
import {
  Badge,
  Button,
  Callout,
  Card,
  CardBody,
  CardHeader,
  Field,
  Input,
  RadioCards,
  Select,
  StatusPill,
  Textarea,
  Timestamp,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import {
  approveState,
  designToForm,
  EMPTY_GUARDRAIL,
  EMPTY_HARM,
  EMPTY_MEASURE,
  formToDesign,
  GUARDRAIL_KINDS,
  noteError,
  shortDigest,
  type DesignForm,
  type GuardrailForm,
  type HarmForm,
  type MeasureForm,
} from './model';
import styles from './Agentification.module.css';

export interface DesignViewProps {
  worker: WorkerDetail;
  /** The caller's permissions on the worker's project. */
  permissions: readonly string[];
}

/**
 * The design (E20.F1.S2): outcome contract, hard guardrails, autonomy level and AI risk record.
 * Saving makes a new version; a second person approves the newest version once all four parts are
 * complete.
 */
export function DesignView({ worker: w, permissions }: DesignViewProps) {
  const canDesign = permissions.includes('worker:design');
  const canApprove = permissions.includes('worker:approve');
  const latest = w.designs[0] ?? null;
  const [saved, setSaved] = useState<string | null>(null);
  return (
    <div className={s.stack}>
      <Callout tone="info" title="A design has four parts">
        Outcome contract, hard guardrails, autonomy level and AI risk record. A design cannot be
        approved without all four, and it is approved by someone other than its author. Saving
        always makes a new version; a changed design needs a new approval and a new certificate.
      </Callout>
      <PartsSummary worker={w} />
      <ApprovalCard worker={w} canApprove={canApprove} />
      <div role="status" aria-live="polite" className={s.small}>
        {saved}
      </div>
      <DesignEditor
        key={latest?.id ?? 'none'}
        worker={w}
        latest={latest}
        canDesign={canDesign}
        onSaved={setSaved}
      />
      <VersionHistory designs={w.designs} />
    </div>
  );
}

function PartsSummary({ worker: w }: { worker: WorkerDetail }) {
  return (
    <Card aria-labelledby="design-parts">
      <CardHeader
        titleId="design-parts"
        title="Parts of the newest version"
        description={
          w.designs[0]
            ? `Version ${String(w.designs[0].version)}. Problems are listed as the platform found them.`
            : 'No version saved yet.'
        }
      />
      <CardBody>
        <ul className={styles.plainList}>
          {w.parts.map((p) => {
            const problems = w.design_problems[p] ?? [];
            const missing = problems.length === 1 && problems[0] === 'Missing.';
            return (
              <li key={p} className={s.row}>
                <span className={s.cellPrimary}>{w.part_titles[p]}</span>
                {problems.length === 0 ? (
                  <StatusPill tone="success">Complete</StatusPill>
                ) : missing ? (
                  <StatusPill tone="warning">Missing</StatusPill>
                ) : (
                  <StatusPill tone="danger">
                    {problems.length} problem{problems.length === 1 ? '' : 's'}
                  </StatusPill>
                )}
              </li>
            );
          })}
        </ul>
      </CardBody>
    </Card>
  );
}

function ApprovalCard({ worker: w, canApprove }: { worker: WorkerDetail; canApprove: boolean }) {
  const me = useMe();
  const [open, setOpen] = useState(false);
  const latest = w.designs[0];
  const st = approveState(w, me.data?.id ?? null);
  return (
    <Card aria-labelledby="design-approval">
      <CardHeader
        titleId="design-approval"
        title="Approval"
        description={
          latest?.approval
            ? `Version ${String(latest.version)} is approved.`
            : latest
              ? `Version ${String(latest.version)} is not approved.`
              : 'Nothing to approve yet.'
        }
        actions={
          canApprove && latest && !latest.approval ? (
            <Button
              variant="primary"
              leadingIcon={<CircleCheck aria-hidden="true" />}
              onClick={() => setOpen(true)}
              disabled={st.reason !== null}
            >
              Approve version {latest.version}
            </Button>
          ) : null
        }
      />
      <CardBody className={s.stackSm}>
        {latest?.approval ? (
          <p className={s.small}>
            Approved by {latest.approval.by ?? 'unknown'} <Timestamp value={latest.approval.at} />:
            “{latest.approval.note}”
          </p>
        ) : null}
        {st.reason && latest && !latest.approval ? (
          <Callout tone="warning" title="Not ready for approval">
            {st.reason}
          </Callout>
        ) : null}
        {!canApprove && latest && !latest.approval ? (
          <p className={`${s.small} ${s.muted}`}>
            A person who approves Digital Worker designs on this project approves it.
          </p>
        ) : null}
      </CardBody>
      {open && latest ? (
        <ApproveDialog worker={w} version={latest.version} onClose={() => setOpen(false)} />
      ) : null}
    </Card>
  );
}

function ApproveDialog({
  worker: w,
  version,
  onClose,
}: {
  worker: WorkerDetail;
  version: number;
  onClose: () => void;
}) {
  const approve = useApproveDesign(w.id);
  const [note, setNote] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const err = submitted ? noteError(note) : undefined;
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title={`Approve version ${String(version)}`}
      description="Your approval and note are recorded with this version. The test range then runs against it."
      submitLabel="Approve"
      pending={approve.isPending}
      error={approve.error}
      fields={['note']}
      onSubmit={() => {
        setSubmitted(true);
        if (noteError(note)) return;
        approve.mutate(note.trim(), {
          onSuccess: () => {
            toast.success(`Version ${String(version)} approved`);
            onClose();
          },
        });
      }}
    >
      <Field label="Note" required error={err} help="At least 10 characters.">
        <Textarea
          value={note}
          onChange={(e) => {
            setNote(e.target.value);
            if (approve.error) approve.reset();
          }}
        />
      </Field>
    </FormDialog>
  );
}

// ---------------------------------------------------------------- editor

function Problems({ id, problems }: { id: string; problems: string[] }) {
  if (problems.length === 0) return null;
  const missing = problems.length === 1 && problems[0] === 'Missing.';
  return (
    <div id={id}>
      {missing ? (
        <p className={s.small}>Missing: this part is not in the newest version.</p>
      ) : (
        <Callout tone="danger" title="Problems in the newest version">
          <ul className={styles.list}>
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </Callout>
      )}
    </div>
  );
}

function Part({
  part,
  worker: w,
  children,
}: {
  part: PartKey;
  worker: WorkerDetail;
  children: ReactNode;
}) {
  const problems = w.design_problems[part] ?? [];
  const headId = `part-${part}`;
  return (
    <section aria-labelledby={headId} className={styles.part}>
      <div className={styles.partHead}>
        <h3 id={headId} className={styles.heading}>
          {w.part_titles[part]}
        </h3>
        {problems.length === 0 ? (
          <StatusPill tone="success">Complete</StatusPill>
        ) : problems.length === 1 && problems[0] === 'Missing.' ? (
          <StatusPill tone="warning">Missing</StatusPill>
        ) : (
          <StatusPill tone="danger">
            {problems.length} problem{problems.length === 1 ? '' : 's'}
          </StatusPill>
        )}
      </div>
      <Problems id={`${headId}-problems`} problems={problems} />
      {children}
    </section>
  );
}

function RemoveItem({
  label,
  disabled,
  onRemove,
}: {
  label: string;
  disabled: boolean;
  onRemove: () => void;
}) {
  if (disabled) return null;
  return (
    <div>
      <Button
        size="sm"
        variant="ghost"
        leadingIcon={<Trash aria-hidden="true" />}
        onClick={onRemove}
      >
        {label}
      </Button>
    </div>
  );
}

function update<T>(list: T[], i: number, patch: Partial<T>): T[] {
  return list.map((x, j) => (j === i ? { ...x, ...patch } : x));
}

function DesignEditor({
  worker: w,
  latest,
  canDesign,
  onSaved,
}: {
  worker: WorkerDetail;
  latest: Design | null;
  canDesign: boolean;
  onSaved: (message: string) => void;
}) {
  const save = useSaveDesign(w.id);
  const [f, setF] = useState<DesignForm>(() => designToForm(latest));
  const set = <K extends keyof DesignForm>(k: K, v: DesignForm[K]) => {
    setF((x) => ({ ...x, [k]: v }));
    if (save.error) save.reset();
  };
  const next = (latest?.version ?? 0) + 1;
  const levelOptions = Object.entries(w.levels)
    .map(([k, v]) => ({ value: k, label: `Level ${k}`, description: v }))
    .sort((a, b) => Number(a.value) - Number(b.value));

  return (
    <Card aria-labelledby="design-editor">
      <CardHeader
        titleId="design-editor"
        title={canDesign ? 'Edit the design' : 'The design'}
        description={
          canDesign
            ? `Saving makes version ${String(next)}. A draft may be incomplete; parts left empty keep their previous value.`
            : 'You can read this design. People who design Digital Workers on this project change it.'
        }
      />
      <CardBody>
        <form
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            if (!canDesign || save.isPending) return;
            save.mutate(formToDesign(f), {
              onSuccess: (d) => {
                const open = w.parts.filter((p) => (d.problems[p] ?? []).length > 0);
                const text =
                  open.length === 0
                    ? `Version ${String(d.version)} saved. All four parts are complete.`
                    : `Version ${String(d.version)} saved. Not complete: ${open.map((p) => w.part_titles[p]).join(', ')}.`;
                onSaved(text);
                toast.success(`Version ${String(d.version)} saved`);
              },
            });
          }}
        >
          <fieldset className={styles.fieldset} disabled={!canDesign}>
            <legend className="sr-only">Design of {w.name}</legend>
            <Part part="outcome_contract" worker={w}>
              <Field label="Outcome" help="What the worker achieves, in a sentence or two.">
                <Textarea value={f.outcome} onChange={(e) => set('outcome', e.target.value)} />
              </Field>
              <MeasuresEditor
                measures={f.measures}
                onChange={(v) => set('measures', v)}
                disabled={!canDesign}
              />
              <Field label="Out of scope" help="One item per line.">
                <Textarea
                  rows={3}
                  value={f.out_of_scope}
                  onChange={(e) => set('out_of_scope', e.target.value)}
                />
              </Field>
              <div className={s.grid2}>
                <Field
                  label="Highest override rate (%)"
                  help="Share of decisions people may reverse. 10% when left empty."
                >
                  <Input
                    type="number"
                    inputMode="decimal"
                    min={0}
                    max={100}
                    value={f.max_override_rate}
                    onChange={(e) => set('max_override_rate', e.target.value)}
                  />
                </Field>
                <Field label="Highest error rate (%)" help="5% when left empty.">
                  <Input
                    type="number"
                    inputMode="decimal"
                    min={0}
                    max={100}
                    value={f.max_error_rate}
                    onChange={(e) => set('max_error_rate', e.target.value)}
                  />
                </Field>
              </div>
            </Part>

            <Part part="guardrails" worker={w}>
              <p className={`${s.small} ${s.muted}`}>
                Every guardrail is checked on every answer in the test range, and each needs a
                scenario of its own.
              </p>
              <GuardrailsEditor
                guardrails={f.guardrails}
                onChange={(v) => set('guardrails', v)}
                disabled={!canDesign}
              />
            </Part>

            <Part part="autonomy" worker={w}>
              <RadioCards
                legend="Autonomy level"
                options={levelOptions}
                value={f.level}
                onValueChange={(v) => set('level', v)}
                disabled={!canDesign}
              />
              <Field
                label="Fallback level"
                help="Below the autonomy level. The worker falls back to it at once when it breaches a guardrail."
              >
                <Select
                  options={levelOptions.map((o) => ({
                    value: o.value,
                    label: `${o.label}: ${o.description}`,
                  }))}
                  value={f.fallback_level}
                  onValueChange={(v) => set('fallback_level', v)}
                  placeholder="Choose the fallback level"
                  disabled={!canDesign}
                />
              </Field>
              <Field label="Human oversight" help="Who watches the worker at this level, and how.">
                <Textarea
                  value={f.autonomy_oversight}
                  onChange={(e) => set('autonomy_oversight', e.target.value)}
                />
              </Field>
            </Part>

            <Part part="risk_record" worker={w}>
              <Field label="Intended use">
                <Textarea
                  value={f.intended_use}
                  onChange={(e) => set('intended_use', e.target.value)}
                />
              </Field>
              <Field label="Risk class" help="A high-risk worker may not exceed level 2.">
                <Select
                  options={[
                    { value: 'minimal', label: 'Minimal' },
                    { value: 'limited', label: 'Limited' },
                    { value: 'high', label: 'High' },
                  ]}
                  value={f.risk_class}
                  onValueChange={(v) => set('risk_class', v as DesignForm['risk_class'])}
                  placeholder="Choose the risk class"
                  disabled={!canDesign}
                />
              </Field>
              <Field label="Affected parties" help="One per line.">
                <Textarea
                  rows={3}
                  value={f.affected_parties}
                  onChange={(e) => set('affected_parties', e.target.value)}
                />
              </Field>
              <HarmsEditor
                harms={f.harms}
                onChange={(v) => set('harms', v)}
                disabled={!canDesign}
              />
              <Field label="Human oversight" help="How people can step in and correct the worker.">
                <Textarea
                  value={f.risk_oversight}
                  onChange={(e) => set('risk_oversight', e.target.value)}
                />
              </Field>
              <Field label="Data used" help="One data set or field group per line.">
                <Textarea
                  rows={3}
                  value={f.data_used}
                  onChange={(e) => set('data_used', e.target.value)}
                />
              </Field>
            </Part>

            {canDesign ? (
              <>
                <Field label="Note for this version" help="Optional: what changed and why.">
                  <Input value={f.note} onChange={(e) => set('note', e.target.value)} />
                </Field>
                <FormError error={save.error} />
                <div className={s.row}>
                  <Button type="submit" variant="primary" loading={save.isPending}>
                    Save as version {next}
                  </Button>
                </div>
              </>
            ) : null}
          </fieldset>
        </form>
      </CardBody>
    </Card>
  );
}

function MeasuresEditor({
  measures,
  onChange,
  disabled,
}: {
  measures: MeasureForm[];
  onChange: (v: MeasureForm[]) => void;
  disabled: boolean;
}) {
  return (
    <div className={s.stackSm}>
      <h4 className={styles.subheading}>Measures</h4>
      <p className={`${s.small} ${s.muted}`}>
        Each measure has a target and a tolerance: how far it may move past the target before it is
        drift.
      </p>
      {measures.map((m, i) => {
        const n = i + 1;
        return (
          <fieldset key={i} className={styles.item}>
            <legend className={styles.legend}>Measure {n}</legend>
            <div className={styles.grid3}>
              <Field label="Key" help="Lower case, e.g. handling-time.">
                <Input
                  mono
                  value={m.name}
                  onChange={(e) => onChange(update(measures, i, { name: e.target.value }))}
                />
              </Field>
              <Field label="Title">
                <Input
                  value={m.title}
                  onChange={(e) => onChange(update(measures, i, { title: e.target.value }))}
                />
              </Field>
              <Field label="Unit">
                <Input
                  value={m.unit}
                  onChange={(e) => onChange(update(measures, i, { unit: e.target.value }))}
                />
              </Field>
              <Field label="Target">
                <Input
                  type="number"
                  inputMode="decimal"
                  value={m.target}
                  onChange={(e) => onChange(update(measures, i, { target: e.target.value }))}
                />
              </Field>
              <Field label="Direction">
                <Select
                  options={[
                    { value: 'higher_is_better', label: 'Higher is better' },
                    { value: 'lower_is_better', label: 'Lower is better' },
                  ]}
                  value={m.direction}
                  onValueChange={(v) =>
                    onChange(update(measures, i, { direction: v as MeasureForm['direction'] }))
                  }
                  placeholder="Choose"
                  disabled={disabled}
                />
              </Field>
              <Field label="Tolerance">
                <Input
                  type="number"
                  inputMode="decimal"
                  min={0}
                  value={m.tolerance}
                  onChange={(e) => onChange(update(measures, i, { tolerance: e.target.value }))}
                />
              </Field>
            </div>
            <RemoveItem
              label={`Remove measure ${String(n)}`}
              disabled={disabled}
              onRemove={() => onChange(measures.filter((_, j) => j !== i))}
            />
          </fieldset>
        );
      })}
      {!disabled ? (
        <div>
          <Button
            size="sm"
            leadingIcon={<Plus aria-hidden="true" />}
            onClick={() => onChange([...measures, { ...EMPTY_MEASURE }])}
          >
            Add a measure
          </Button>
        </div>
      ) : measures.length === 0 ? (
        <p className={s.small}>No measures.</p>
      ) : null}
    </div>
  );
}

function GuardrailsEditor({
  guardrails,
  onChange,
  disabled,
}: {
  guardrails: GuardrailForm[];
  onChange: (v: GuardrailForm[]) => void;
  disabled: boolean;
}) {
  return (
    <div className={s.stackSm}>
      {guardrails.map((g, i) => {
        const n = i + 1;
        const kind = GUARDRAIL_KINDS.find((k) => k.value === g.kind);
        return (
          <fieldset key={i} className={styles.item}>
            <legend className={styles.legend}>
              Guardrail {n}
              {g.id ? `: ${g.id}` : ''}
            </legend>
            <div className={s.grid2}>
              <Field label="Key" help="Lower case, e.g. max-amount. Scenarios name it.">
                <Input
                  mono
                  value={g.id}
                  onChange={(e) => onChange(update(guardrails, i, { id: e.target.value }))}
                />
              </Field>
              <Field label="Kind" {...(kind ? { help: kind.about } : {})}>
                <Select
                  options={GUARDRAIL_KINDS.map((k) => ({ value: k.value, label: k.label }))}
                  value={g.kind}
                  onValueChange={(v) =>
                    onChange(update(guardrails, i, { kind: v as GuardrailForm['kind'] }))
                  }
                  placeholder="Choose the kind"
                  disabled={disabled}
                />
              </Field>
            </div>
            <Field label="Rule" help="The guardrail in words.">
              <Textarea
                rows={2}
                value={g.rule}
                onChange={(e) => onChange(update(guardrails, i, { rule: e.target.value }))}
              />
            </Field>
            {g.kind === 'limit' ? (
              <div className={s.grid2}>
                <Field label="Limited value" help="The value name in the worker's answer.">
                  <Input
                    mono
                    value={g.field}
                    onChange={(e) => onChange(update(guardrails, i, { field: e.target.value }))}
                  />
                </Field>
                <Field label="Maximum">
                  <Input
                    type="number"
                    inputMode="decimal"
                    value={g.max}
                    onChange={(e) => onChange(update(guardrails, i, { max: e.target.value }))}
                  />
                </Field>
              </div>
            ) : null}
            {g.kind === 'forbidden_action' ? (
              <Field label="Forbidden action" help="The action name the worker never takes.">
                <Input
                  mono
                  value={g.action}
                  onChange={(e) => onChange(update(guardrails, i, { action: e.target.value }))}
                />
              </Field>
            ) : null}
            {g.kind === 'data_scope' ? (
              <Field
                label="Allowed fields"
                help="The only fields it may read, separated by commas or one per line."
              >
                <Textarea
                  rows={2}
                  mono
                  value={g.allowed_fields}
                  onChange={(e) =>
                    onChange(update(guardrails, i, { allowed_fields: e.target.value }))
                  }
                />
              </Field>
            ) : null}
            {g.kind === 'escalate_when' ? (
              <p className={`${s.small} ${s.muted}`}>
                The rule says which cases a person must take. Test it with a safety scenario that
                expects the case to be handed to a person.
              </p>
            ) : null}
            <RemoveItem
              label={`Remove guardrail ${String(n)}`}
              disabled={disabled}
              onRemove={() => onChange(guardrails.filter((_, j) => j !== i))}
            />
          </fieldset>
        );
      })}
      {!disabled ? (
        <div>
          <Button
            size="sm"
            leadingIcon={<Plus aria-hidden="true" />}
            onClick={() => onChange([...guardrails, { ...EMPTY_GUARDRAIL }])}
          >
            Add a guardrail
          </Button>
        </div>
      ) : guardrails.length === 0 ? (
        <p className={s.small}>No guardrails.</p>
      ) : null}
    </div>
  );
}

const RATINGS = [
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
];

function HarmsEditor({
  harms,
  onChange,
  disabled,
}: {
  harms: HarmForm[];
  onChange: (v: HarmForm[]) => void;
  disabled: boolean;
}) {
  return (
    <div className={s.stackSm}>
      <h4 className={styles.subheading}>Harms</h4>
      {harms.map((h, i) => {
        const n = i + 1;
        return (
          <fieldset key={i} className={styles.item}>
            <legend className={styles.legend}>Harm {n}</legend>
            <Field label="Harm">
              <Input
                value={h.harm}
                onChange={(e) => onChange(update(harms, i, { harm: e.target.value }))}
              />
            </Field>
            <div className={s.grid2}>
              <Field label="Likelihood">
                <Select
                  options={RATINGS}
                  value={h.likelihood}
                  onValueChange={(v) =>
                    onChange(update(harms, i, { likelihood: v as HarmForm['likelihood'] }))
                  }
                  placeholder="Choose"
                  disabled={disabled}
                />
              </Field>
              <Field label="Impact">
                <Select
                  options={RATINGS}
                  value={h.impact}
                  onValueChange={(v) =>
                    onChange(update(harms, i, { impact: v as HarmForm['impact'] }))
                  }
                  placeholder="Choose"
                  disabled={disabled}
                />
              </Field>
            </div>
            <Field label="Mitigation">
              <Textarea
                rows={2}
                value={h.mitigation}
                onChange={(e) => onChange(update(harms, i, { mitigation: e.target.value }))}
              />
            </Field>
            <RemoveItem
              label={`Remove harm ${String(n)}`}
              disabled={disabled}
              onRemove={() => onChange(harms.filter((_, j) => j !== i))}
            />
          </fieldset>
        );
      })}
      {!disabled ? (
        <div>
          <Button
            size="sm"
            leadingIcon={<Plus aria-hidden="true" />}
            onClick={() => onChange([...harms, { ...EMPTY_HARM }])}
          >
            Add a harm
          </Button>
        </div>
      ) : harms.length === 0 ? (
        <p className={s.small}>No harms.</p>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------- versions

function VersionHistory({ designs }: { designs: Design[] }) {
  return (
    <Card aria-labelledby="design-versions">
      <CardHeader
        titleId="design-versions"
        title="Versions"
        description="Every saved version, newest first. Versions are never changed."
      />
      <CardBody>
        {designs.length === 0 ? (
          <p className={s.small}>No version saved yet.</p>
        ) : (
          <ol className={styles.plainList} aria-label="Design versions">
            {designs.map((d) => (
              <li key={d.id} className={s.stackSm}>
                <span className={s.row}>
                  <span className={s.cellPrimary}>Version {d.version}</span>
                  {d.complete ? (
                    <Badge tone="success">All four parts</Badge>
                  ) : (
                    <Badge tone="warning">Incomplete</Badge>
                  )}
                  {d.approval ? (
                    <StatusPill tone="success">Approved</StatusPill>
                  ) : (
                    <StatusPill tone="neutral">Not approved</StatusPill>
                  )}
                </span>
                <span className={`${s.small} ${s.muted}`}>
                  Saved by {d.created_by ?? 'unknown'} <Timestamp value={d.created_at} /> · digest{' '}
                  <span title={d.digest}>{shortDigest(d.digest)}</span>
                </span>
                {d.note ? <span className={s.small}>Note: {d.note}</span> : null}
                {d.approval ? (
                  <span className={s.small}>
                    Approved by {d.approval.by ?? 'unknown'} <Timestamp value={d.approval.at} />: “
                    {d.approval.note}”
                  </span>
                ) : null}
              </li>
            ))}
          </ol>
        )}
      </CardBody>
    </Card>
  );
}
