import { useEffect, useState } from 'react';
import { useBlueprintAssistant } from '@/api/learning';
import type { AssistantOut, AssistantQuestion } from '@/api/learning-types';
import type { Project } from '@/api/types';
import { FormError } from '@/app/FormError';
import {
  Badge,
  Button,
  Callout,
  CheckboxGroup,
  Mono,
  RadioCards,
  Sheet,
  Skeleton,
  Spinner,
  StatusPill,
} from '@/ui';
import s from '../shared.module.css';
import styles from './Learning.module.css';

type Answers = Record<string, string | string[]>;

export interface BlueprintAssistantProps {
  project: Project;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** True when the editor holds changes that are not saved; using the draft replaces them. */
  editorDirty: boolean;
  /** Puts the draft's YAML into the editor. Nothing is saved. */
  onUse: (yaml: string) => void;
}

const SLOT_LABELS: Record<string, string> = {
  'source.adapter': 'Source system',
  'target.adapter': 'Target system',
  domain_packs: 'Business area',
  compliance_packs: 'Compliance',
  pattern_packs: 'Delivery pattern',
};

/** Answers kept only when they have a value, as the API expects. */
function clean(a: Answers): Answers {
  return Object.fromEntries(
    Object.entries(a).filter(([, v]) => (Array.isArray(v) ? v.length > 0 : Boolean(v))),
  );
}

/**
 * Blueprint assistant (E03.F1.S3): questions answered from the published packs, a suggestion with
 * its reason for each answer, and a draft checked like any blueprint. It saves nothing: the draft
 * goes into the editor, where the person reviews it and saves a version themselves.
 */
export function BlueprintAssistant({
  project,
  open,
  onOpenChange,
  editorDirty,
  onUse,
}: BlueprintAssistantProps) {
  const assist = useBlueprintAssistant(project.id);
  const [answers, setAnswers] = useState<Answers>({});
  const [step, setStep] = useState(0);
  const [out, setOut] = useState<AssistantOut | null>(null);
  const { mutate } = assist;

  // Ask for the questions when the panel opens.
  useEffect(() => {
    if (open && out === null) mutate({ answers: {} }, { onSuccess: setOut });
  }, [open, out, mutate]);

  function ask(nextStep: number) {
    setStep(nextStep);
    mutate({ answers: clean(answers) }, { onSuccess: setOut });
  }

  const questions = out?.questions ?? [];
  const last = questions.length; // the draft step
  const question = step < last ? questions[step] : undefined;

  return (
    <Sheet
      open={open}
      onOpenChange={onOpenChange}
      size="lg"
      title="Blueprint assistant"
      description="A few questions answered from the published packs. It suggests packs and drafts a blueprint for you to review."
    >
      <div className={s.stack}>
        <Callout tone="info" title="Nothing is saved yet">
          The assistant only suggests. Put its draft into the editor, review every section, then
          save a version yourself.
        </Callout>
        {out === null ? (
          assist.error ? (
            <div className={s.stackSm}>
              <FormError error={assist.error} />
              <div className={s.row}>
                <Button
                  variant="secondary"
                  loading={assist.isPending}
                  onClick={() => mutate({ answers: {} }, { onSuccess: setOut })}
                >
                  Try again
                </Button>
              </div>
            </div>
          ) : (
            <Skeleton height="12rem" />
          )
        ) : (
          <>
            <nav aria-label="Assistant steps">
              <ol className={styles.steps}>
                {questions.map((q, i) => (
                  <li key={q.key}>
                    <button
                      type="button"
                      aria-current={i === step ? 'step' : undefined}
                      onClick={() => ask(i)}
                    >
                      {i + 1}. {stepName(q.key)}
                      {answered(answers[q.key]) ? (
                        <span className="sr-only"> (answered)</span>
                      ) : null}
                    </button>
                  </li>
                ))}
                <li>
                  <button
                    type="button"
                    aria-current={step === last ? 'step' : undefined}
                    onClick={() => ask(last)}
                  >
                    {last + 1}. Draft
                  </button>
                </li>
              </ol>
            </nav>

            {question ? (
              <QuestionStep
                key={question.key}
                question={question}
                value={answers[question.key]}
                onChange={(v) => setAnswers((prev) => ({ ...prev, [question.key]: v }))}
              />
            ) : (
              <DraftStep
                out={out}
                editorDirty={editorDirty}
                onUse={(yaml) => {
                  onUse(yaml);
                  onOpenChange(false);
                }}
              />
            )}

            <div className={styles.stepNav}>
              <Button variant="secondary" disabled={step === 0} onClick={() => ask(step - 1)}>
                Back
              </Button>
              {step < last ? (
                <Button variant="primary" onClick={() => ask(step + 1)}>
                  {step + 1 === last ? 'See the draft' : 'Next'}
                </Button>
              ) : null}
            </div>

            <div className={s.row} role="status" aria-live="polite">
              {assist.isPending ? (
                <>
                  <Spinner size={14} /> <span className={s.small}>Checking your answers…</span>
                </>
              ) : (
                <span className={`${s.small} ${s.muted}`}>{summary(out)}</span>
              )}
            </div>
            {assist.error ? <FormError error={assist.error} /> : null}

            <Suggestions out={out} />
          </>
        )}
      </div>
    </Sheet>
  );
}

function answered(v: string | string[] | undefined): boolean {
  return Array.isArray(v) ? v.length > 0 : Boolean(v);
}

const STEP_NAMES: Record<string, string> = {
  source: 'Source',
  target: 'Target',
  pattern: 'Kind of move',
  domains: 'Business areas',
  standards: 'Standards',
  patterns: 'Delivery patterns',
};

function stepName(key: string): string {
  return STEP_NAMES[key] ?? key;
}

function summary(out: AssistantOut): string {
  const parts = [
    `${String(out.suggestions.length)} suggestion${out.suggestions.length === 1 ? '' : 's'}`,
    `${String(out.problems.length)} problem${out.problems.length === 1 ? '' : 's'}`,
  ];
  if (out.check) {
    parts.push(
      out.check.ok
        ? 'draft checked: no blocking problems'
        : `draft checked: ${String(out.check.blocking)} blocking`,
    );
  } else {
    parts.push('no draft yet');
  }
  return `${parts.join(', ')}.`;
}

function QuestionStep({
  question: q,
  value,
  onChange,
}: {
  question: AssistantQuestion;
  value: string | string[] | undefined;
  onChange: (v: string | string[]) => void;
}) {
  const options = q.options.map((o) => ({
    value: o.value,
    label: o.ref ? `${o.label} (${o.ref})` : o.label,
    ...(o.description || (o.standards && o.standards.length > 0)
      ? {
          description: [
            o.description,
            o.standards && o.standards.length > 0 ? `Standards: ${o.standards.join(', ')}` : '',
          ]
            .filter(Boolean)
            .join(' '),
        }
      : {}),
  }));
  if (options.length === 0) {
    return (
      <div className={styles.step}>
        <h3 className={styles.itemTitle}>{q.question}</h3>
        <p className={s.small}>
          No published pack offers an answer to this yet. Skip it, or publish a pack in the pack
          library first.
        </p>
      </div>
    );
  }
  return (
    <div className={styles.step}>
      {q.multiple ? (
        <CheckboxGroup
          legend={q.question}
          help="Choose any that apply, or none."
          options={options}
          value={Array.isArray(value) ? value : []}
          onValueChange={onChange}
          maxHeight="22rem"
        />
      ) : (
        <RadioCards
          legend={q.question}
          options={options}
          value={typeof value === 'string' ? value : ''}
          onValueChange={onChange}
        />
      )}
    </div>
  );
}

function Suggestions({ out }: { out: AssistantOut }) {
  if (out.suggestions.length === 0 && out.problems.length === 0) return null;
  return (
    <section aria-labelledby="assistant-suggestions" className={s.stackSm}>
      <h3 id="assistant-suggestions" className={styles.itemTitle}>
        Suggestions so far
      </h3>
      {out.suggestions.length > 0 ? (
        <ul className={styles.plainList}>
          {out.suggestions.map((sg) => (
            <li key={`${sg.slot}:${sg.ref}`} className={s.cellStack}>
              <span className={s.row}>
                <Badge>{SLOT_LABELS[sg.slot] ?? sg.slot}</Badge>
                <Mono>{sg.ref}</Mono>
              </span>
              <span className={`${s.small} ${s.muted}`}>{sg.reason}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {out.problems.length > 0 ? (
        <Callout tone="warning" title="Problems">
          <ul className={styles.list}>
            {out.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </Callout>
      ) : null}
    </section>
  );
}

function DraftStep({
  out,
  editorDirty,
  onUse,
}: {
  out: AssistantOut;
  editorDirty: boolean;
  onUse: (yaml: string) => void;
}) {
  if (!out.complete || !out.draft_yaml) {
    return (
      <Callout tone="info" title="No draft yet">
        Answer which system you are moving from, which you are moving to, and the kind of move. The
        draft is built and checked once those three are answered.
      </Callout>
    );
  }
  const check = out.check;
  return (
    <section aria-labelledby="assistant-draft" className={s.stackSm}>
      <div className={s.row}>
        <h3 id="assistant-draft" className={styles.itemTitle}>
          Checked draft
        </h3>
        {check ? (
          check.ok ? (
            <StatusPill tone="success">No blocking problems</StatusPill>
          ) : (
            <StatusPill tone="danger">
              {check.blocking} blocking problem{check.blocking === 1 ? '' : 's'}
            </StatusPill>
          )
        ) : null}
        {check && check.warnings > 0 ? (
          <StatusPill tone="warning">
            {check.warnings} warning{check.warnings === 1 ? '' : 's'}
          </StatusPill>
        ) : null}
      </div>
      {check && check.issues.length > 0 ? (
        <ul className={styles.plainList} aria-label="Problems in the draft">
          {check.issues.map((i, n) => (
            <li key={`${i.path}-${i.code}-${String(n)}`} className={s.cellStack}>
              <span className={s.row}>
                <StatusPill tone={i.severity === 'blocking' ? 'danger' : 'warning'}>
                  {i.severity === 'blocking' ? 'Blocking' : 'Warning'}
                </StatusPill>
                <Mono>{i.path}</Mono>
              </span>
              <span className={s.small}>{i.message}</span>
              <span className={`${s.small} ${s.muted}`}>{i.fix}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <pre
        className={styles.yaml}
        // Scrollable, so it must be reachable by keyboard (WCAG 2.1.1).
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
        aria-label="Draft blueprint (YAML)"
      >
        {out.draft_yaml}
      </pre>
      <div className={s.stackSm}>
        <div className={s.row}>
          <Button
            variant="primary"
            aria-describedby="use-draft-help"
            onClick={() => onUse(out.draft_yaml ?? '')}
          >
            Use this draft in the editor
          </Button>
        </div>
        <p id="use-draft-help" className={`${s.small} ${s.muted}`}>
          The YAML goes into the editor&apos;s file view. Nothing is saved until you save a version.
          {editorDirty ? ' It replaces the unsaved changes in the editor.' : ''}
        </p>
      </div>
    </section>
  );
}
