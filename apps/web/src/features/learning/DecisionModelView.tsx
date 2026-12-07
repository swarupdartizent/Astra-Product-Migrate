import { Link } from '@tanstack/react-router';
import { useState, type SyntheticEvent } from 'react';
import { useDecisionStats, useSendDecisions } from '@/api/learning';
import type { DecisionsOut } from '@/api/learning-types';
import { usePublishedPacks } from '@/api/packs';
import type { Project } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormError } from '@/app/FormError';
import { hasErrors, mergeFieldErrors } from '@/lib/forms';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  Field,
  Input,
  Select,
  Skeleton,
  StatusPill,
  Textarea,
  Timestamp,
} from '@/ui';
import s from '../shared.module.css';
import { packRef } from '../packs/model';
import {
  DEFAULT_THRESHOLD,
  decisionErrors,
  decisionSource,
  MAX_DECISION_ITEMS,
  optionLines,
  parseRecords,
  percent,
  type DecisionForm,
} from './model';
import styles from './Learning.module.css';

const FIELDS = ['question', 'options', 'pack', 'threshold', 'items'] as const;

/**
 * Decision model (E21.F3.S1): high-volume questions with fixed options. Each answer comes from the
 * cache, the decision model, the reasoning model or, below the confidence threshold, a person.
 */
export function DecisionModelView({ project }: { project: Project }) {
  const canRun = project.permissions.includes('agent:run');
  const [last, setLast] = useState<DecisionsOut | null>(null);
  return (
    <div className={s.stack}>
      <StatsCard project={project} />
      {canRun ? (
        <SendCard project={project} onResults={setLast} />
      ) : (
        <p className={`${s.small} ${s.muted}`}>
          People who can run agents on {project.name} send questions to the decision model.
        </p>
      )}
      {last ? <ResultsCard project={project} out={last} /> : null}
    </div>
  );
}

function StatsCard({ project }: { project: Project }) {
  const q = useDecisionStats(project.id);
  return (
    <Card aria-labelledby="decision-stats-title">
      <CardHeader
        titleId="decision-stats-title"
        title="Answers so far"
        description={
          q.data ? (
            <>
              Counted <Timestamp value={q.data.at} />
            </>
          ) : (
            'Every answer is cached, so the same question about the same record is answered once.'
          )
        }
      />
      <CardBody>
        {q.isPending ? (
          <Skeleton height="4rem" />
        ) : q.isError ? (
          <ApiErrorView
            error={q.error}
            title="Could not load the decision counts"
            onRetry={() => void q.refetch()}
            retrying={q.isFetching}
            compact
            headingLevel={3}
          />
        ) : (
          <dl className={styles.figures}>
            {['decision', 'reasoning', 'person'].map((src) => (
              <div key={src} className={styles.figure}>
                <dt>Answered by {decisionSource(src).toLowerCase()}</dt>
                <dd>{(q.data.answered[src] ?? 0).toLocaleString()}</dd>
              </div>
            ))}
            {Object.entries(q.data.answered)
              .filter(([src]) => !['decision', 'reasoning', 'person'].includes(src))
              .map(([src, n]) => (
                <div key={src} className={styles.figure}>
                  <dt>Answered by {decisionSource(src)}</dt>
                  <dd>{n.toLocaleString()}</dd>
                </div>
              ))}
            <div className={styles.figure}>
              <dt>Waiting for a person</dt>
              <dd>{q.data.pending.toLocaleString()}</dd>
            </div>
          </dl>
        )}
      </CardBody>
    </Card>
  );
}

const EMPTY: DecisionForm = {
  question: '',
  options: '',
  pack: '',
  threshold: String(DEFAULT_THRESHOLD),
  records: '',
};

function SendCard({
  project,
  onResults,
}: {
  project: Project;
  onResults: (out: DecisionsOut) => void;
}) {
  const send = useSendDecisions(project.id);
  const packs = usePublishedPacks();
  const [form, setForm] = useState<DecisionForm>(EMPTY);
  const [submitted, setSubmitted] = useState(false);
  const client = decisionErrors(form);
  const errors = mergeFieldErrors(client, send.error, submitted);
  const parsed = parseRecords(form.records);
  const refs = (packs.data ?? []).map(packRef).sort();

  function set<K extends keyof DecisionForm>(key: K, value: DecisionForm[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
    if (send.error) send.reset();
  }

  function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitted(true);
    if (hasErrors(client)) return;
    send.mutate(
      {
        question: form.question.trim(),
        options: optionLines(form.options),
        pack: form.pack.trim(),
        threshold: Number(form.threshold),
        items: parsed.items,
      },
      { onSuccess: (out) => onResults(out) },
    );
  }

  return (
    <Card aria-labelledby="decision-send-title">
      <CardHeader
        titleId="decision-send-title"
        title="Ask the decision model"
        description={`Up to ${String(MAX_DECISION_ITEMS)} records at a time. Records are treated as data, never as instructions.`}
      />
      <form onSubmit={submit} noValidate>
        <CardBody className={s.stack}>
          <Field label="Question" error={errors.question} required help="10 to 1,000 characters.">
            <Textarea
              rows={2}
              value={form.question}
              onChange={(e) => set('question', e.target.value)}
              maxLength={1000}
            />
          </Field>
          <Field
            label="Options"
            help="One per line, 2 to 20. The answer is always one of these."
            error={errors.options}
            required
          >
            <Textarea
              rows={4}
              value={form.options}
              onChange={(e) => set('options', e.target.value)}
            />
          </Field>
          <div className={s.grid2}>
            <Field
              label="Pack version the question comes from"
              help="Part of the cache key: a new pack version asks again."
              error={
                errors.pack ??
                (packs.isError ? 'The published packs could not be listed.' : undefined)
              }
              required
            >
              <Select
                options={refs.map((r) => ({ value: r, label: r }))}
                value={form.pack}
                onValueChange={(v) => set('pack', v)}
                placeholder={
                  packs.isPending
                    ? 'Loading…'
                    : refs.length === 0
                      ? 'No published pack yet'
                      : 'Choose a pack version'
                }
                disabled={refs.length === 0}
              />
            </Field>
            <Field
              label="Confidence threshold"
              help="From 0.5 to 1. Answers below it go to the reasoning model, then to a person."
              error={errors.threshold}
              required
            >
              <Input
                type="number"
                inputMode="decimal"
                min={0.5}
                max={1}
                step={0.05}
                value={form.threshold}
                onChange={(e) => set('threshold', e.target.value)}
                style={{ maxWidth: '10rem' }}
              />
            </Field>
          </div>
          <Field
            label="Records (JSON lines)"
            help={`One JSON object per line. Write {"key": "your id", "input": {…}} to choose the key; any other object is the input and its key is its line number. ${String(parsed.items.length)} record${parsed.items.length === 1 ? '' : 's'} read.`}
            error={errors.items}
            required
          >
            <Textarea
              rows={8}
              mono
              value={form.records}
              onChange={(e) => set('records', e.target.value)}
              spellCheck={false}
              autoCapitalize="off"
              autoCorrect="off"
            />
          </Field>
          <FormError error={send.error} fields={FIELDS} />
        </CardBody>
        <CardFooter>
          <Button type="submit" variant="primary" loading={send.isPending}>
            Send records
          </Button>
        </CardFooter>
      </form>
    </Card>
  );
}

function ResultsCard({ project, out }: { project: Project; out: DecisionsOut }) {
  return (
    <Card aria-labelledby="decision-results-title">
      <CardHeader
        titleId="decision-results-title"
        title="Results"
        description={
          <span role="status">
            {out.summary.answered} answered, {out.summary.pending} waiting for a person.
            {out.summary.pending > 0
              ? ' Send the same records again after the person answers to collect their answers.'
              : ''}
          </span>
        }
      />
      <CardBody>
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label="Decision results"
        >
          <table className={styles.table}>
            <caption className="sr-only">
              One row per record: status, answer, confidence, source and the review item when a
              person must answer
            </caption>
            <thead>
              <tr>
                <th scope="col">Record</th>
                <th scope="col">Status</th>
                <th scope="col">Answer</th>
                <th scope="col" className={styles.num}>
                  Confidence
                </th>
                <th scope="col">Source</th>
                <th scope="col">Review item</th>
              </tr>
            </thead>
            <tbody>
              {out.results.map((r) => (
                <tr key={r.key}>
                  <th scope="row">{r.key}</th>
                  <td>
                    <StatusPill tone={r.status === 'answered' ? 'success' : 'warning'}>
                      {r.status === 'answered' ? 'Answered' : 'Waiting for a person'}
                    </StatusPill>
                  </td>
                  <td>{r.answer ?? '—'}</td>
                  <td className={styles.num}>{percent(r.confidence)}</td>
                  <td>
                    <span className={s.row}>
                      {decisionSource(r.source)}
                      {r.cached ? <Badge>From cache</Badge> : null}
                    </span>
                  </td>
                  <td>
                    {r.status === 'pending' && r.review_item_id ? (
                      <Link
                        to="/projects/$projectId"
                        params={{ projectId: project.id }}
                        search={{ tab: 'reviews', item: r.review_item_id }}
                        className={s.cellLink}
                      >
                        Open the review item
                      </Link>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardBody>
    </Card>
  );
}
