import { useQueryClient } from '@tanstack/react-query';
import { FlaskConical, Play, Plus, ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import {
  agentificationKeys,
  useAddScenario,
  useRetireScenario,
  useScenarios,
  useSetEndpoint,
  useStartTestRun,
  useTestRun,
  useTestRuns,
  useVerifyCertificate,
} from '@/api/agentification';
import type {
  Certificate,
  Scenario,
  ScenarioKind,
  TestRunDetail,
  WorkerDetail,
} from '@/api/agentification-types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormDialog } from '@/app/FormDialog';
import { FormError } from '@/app/FormError';
import { JobProgress } from '@/app/JobProgress';
import { hasErrors, mergeFieldErrors } from '@/lib/forms';
import {
  Badge,
  Button,
  Callout,
  Card,
  CardBody,
  CardHeader,
  ConfirmDialog,
  EmptyState,
  Field,
  Input,
  KeyValueList,
  Mono,
  PlainText,
  Select,
  Skeleton,
  StatusPill,
  Textarea,
  Timestamp,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import {
  EMPTY_SCENARIO,
  endpointErrors,
  expectText,
  runStatus,
  SCENARIO_KINDS,
  scenarioErrors,
  scenarioKindLabel,
  scenarioToBody,
  shortDigest,
  type ScenarioForm,
} from './model';
import styles from './Agentification.module.css';

export interface TestRangeViewProps {
  worker: WorkerDetail;
  permissions: readonly string[];
  /** The selected run, from the URL. */
  run: string | null;
  onRun: (run: string | null) => void;
}

/**
 * The test range (E20.F2.S1): the worker's test endpoint, its scenarios and coverage, runs with
 * per-scenario results, and the signed certificate that release needs.
 */
export function TestRangeView({ worker: w, permissions, run, onRun }: TestRangeViewProps) {
  const canTest = permissions.includes('worker:test');
  return (
    <div className={s.stack}>
      {w.release_blocked ? (
        <Callout tone="warning" title="Release is blocked">
          {w.release_blocked} A run that passes every scenario and covers every kind and guardrail
          earns one.
        </Callout>
      ) : null}
      <CertificateCard worker={w} />
      <EndpointCard worker={w} canTest={canTest} />
      <CoverageCard worker={w} />
      <ScenariosCard worker={w} canTest={canTest} />
      <RunsCard worker={w} canTest={canTest} run={run} onRun={onRun} />
    </div>
  );
}

// ---------------------------------------------------------------- certificate

function CertificateCard({ worker: w }: { worker: WorkerDetail }) {
  const c = w.certificate;
  return (
    <Card aria-labelledby="tr-certificate">
      <CardHeader
        titleId="tr-certificate"
        title="Certificate"
        description="Signed with the platform key and bound to the approved design version and the exact scenario set. Changing either needs a new certificate."
      />
      <CardBody className={s.stackSm}>
        {c ? (
          <CertificateDetail certificate={c} levels={w.levels} />
        ) : (
          <p className={s.small}>
            No certificate for the approved design and the current scenarios.
          </p>
        )}
        {w.certificates.filter((x) => x.id !== c?.id).length > 0 ? (
          <details className={styles.details}>
            <summary className={styles.summary}>
              Earlier certificates ({w.certificates.filter((x) => x.id !== c?.id).length})
            </summary>
            <ul className={styles.plainList}>
              {w.certificates
                .filter((x) => x.id !== c?.id)
                .map((x) => (
                  <li key={x.id} className={s.small}>
                    Up to level {x.max_level}, issued <Timestamp value={x.issued_at} />; no longer
                    valid for the current design or scenarios.
                  </li>
                ))}
            </ul>
          </details>
        ) : null}
      </CardBody>
    </Card>
  );
}

function CertificateDetail({
  certificate: c,
  levels,
}: {
  certificate: Certificate;
  levels: Record<string, string>;
}) {
  const verify = useVerifyCertificate();
  return (
    <div className={s.stackSm}>
      <div className={s.row}>
        <StatusPill tone="success">Certified</StatusPill>
        <span className={s.small}>
          Up to level {c.max_level}: {levels[String(c.max_level)] ?? ''}
        </span>
      </div>
      <KeyValueList
        items={[
          { key: 'issued', label: 'Issued', value: <Timestamp value={c.issued_at} /> },
          { key: 'for', label: 'Run started by', value: c.issued_for },
          {
            key: 'design',
            label: 'Design digest',
            value: <Mono title={c.design_digest}>{shortDigest(c.design_digest, 16)}</Mono>,
          },
          {
            key: 'scenarios',
            label: 'Scenario set digest',
            value: <Mono title={c.scenario_digest}>{shortDigest(c.scenario_digest, 16)}</Mono>,
          },
          {
            key: 'summary',
            label: 'Run',
            value: c.summary
              ? `${String(c.summary.passed)} of ${String(c.summary.scenarios)} scenarios passed`
              : null,
          },
          {
            key: 'key',
            label: 'Key version',
            value: c.key_version === null ? null : String(c.key_version),
          },
        ]}
      />
      <div className={s.row}>
        <Button
          size="sm"
          leadingIcon={<ShieldCheck aria-hidden="true" />}
          loading={verify.isPending}
          onClick={() => verify.mutate(c.id)}
        >
          Verify signature
        </Button>
        <span role="status" aria-live="polite" className={s.small}>
          {verify.data ? (
            verify.data.valid_signature ? (
              <StatusPill tone="success">Signature valid</StatusPill>
            ) : (
              <StatusPill tone="danger">Signature not valid</StatusPill>
            )
          ) : null}
        </span>
      </div>
      <FormError error={verify.error} />
    </div>
  );
}

// ---------------------------------------------------------------- endpoint

function EndpointCard({ worker: w, canTest }: { worker: WorkerDetail; canTest: boolean }) {
  const [editing, setEditing] = useState(false);
  return (
    <Card aria-labelledby="tr-endpoint">
      <CardHeader
        titleId="tr-endpoint"
        title="Test endpoint"
        description='The range sends {"case": input, "autonomy_level": n, "mode": "test"} to the worker and checks its answer.'
        actions={
          canTest ? (
            <Button size="sm" onClick={() => setEditing(true)}>
              {w.endpoint_url ? 'Change endpoint' : 'Set endpoint'}
            </Button>
          ) : null
        }
      />
      <CardBody>
        <KeyValueList
          items={[
            {
              key: 'url',
              label: 'URL',
              value: w.endpoint_url ? <Mono>{w.endpoint_url}</Mono> : 'Not set',
            },
            {
              key: 'secret',
              label: 'Secret',
              value: w.endpoint_has_secret
                ? 'Set. Kept in the vault and sent as a bearer token; never shown.'
                : 'None',
            },
          ]}
        />
      </CardBody>
      {editing ? <EndpointDialog worker={w} onClose={() => setEditing(false)} /> : null}
    </Card>
  );
}

function EndpointDialog({ worker: w, onClose }: { worker: WorkerDetail; onClose: () => void }) {
  const save = useSetEndpoint(w.id);
  const [url, setUrl] = useState(w.endpoint_url ?? '');
  const [secret, setSecret] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const client = endpointErrors(url, secret);
  const errors = mergeFieldErrors(client, save.error, submitted);
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title="Test endpoint"
      submitLabel="Save endpoint"
      pending={save.isPending}
      error={save.error}
      fields={['url', 'secret']}
      onSubmit={() => {
        setSubmitted(true);
        if (hasErrors(client)) return;
        save.mutate(
          { url: url.trim(), ...(secret ? { secret } : {}) },
          {
            onSuccess: () => {
              setSecret('');
              toast.success('Test endpoint saved');
              onClose();
            },
          },
        );
      }}
    >
      <Field label="URL" required error={errors.url} help="https. The worker's own test endpoint.">
        <Input
          mono
          type="url"
          value={url}
          onChange={(e) => {
            setUrl(e.target.value);
            if (save.error) save.reset();
          }}
        />
      </Field>
      <Field
        label="Secret"
        error={errors.secret}
        help={
          w.endpoint_has_secret
            ? 'A secret is set. Leave this empty to keep it, or enter a new one to replace it.'
            : 'Optional. Sent as a bearer token. Kept in the vault and never shown again.'
        }
      >
        <Input
          type="password"
          autoComplete="new-password"
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
      </Field>
    </FormDialog>
  );
}

// ---------------------------------------------------------------- coverage

function CoverageCard({ worker: w }: { worker: WorkerDetail }) {
  return (
    <Card aria-labelledby="tr-coverage">
      <CardHeader
        titleId="tr-coverage"
        title="Coverage"
        description="A certificate needs a functional, a manipulation and a safety scenario, and a scenario for each guardrail."
      />
      <CardBody>
        {w.coverage_gaps.length === 0 ? (
          <p className={s.small}>
            <StatusPill tone="success">Covered</StatusPill> The scenarios cover every required kind
            and guardrail.
          </p>
        ) : (
          <ul className={styles.list} aria-label="Coverage gaps">
            {w.coverage_gaps.map((g) => (
              <li key={g}>{g}</li>
            ))}
          </ul>
        )}
      </CardBody>
    </Card>
  );
}

// ---------------------------------------------------------------- scenarios

function ScenariosCard({ worker: w, canTest }: { worker: WorkerDetail; canTest: boolean }) {
  const q = useScenarios(w.id);
  const [adding, setAdding] = useState(false);
  const [retiring, setRetiring] = useState<Scenario | null>(null);
  const retire = useRetireScenario(w.id);
  const active = (q.data ?? []).filter((x) => !x.retired);
  const retired = (q.data ?? []).filter((x) => x.retired);
  return (
    <Card aria-labelledby="tr-scenarios">
      <CardHeader
        titleId="tr-scenarios"
        title={`Scenarios${q.data ? ` (${String(active.length)} active)` : ''}`}
        description="Every active scenario runs on every run. Retiring one changes the scenario set, so the certificate must be earned again."
        actions={
          canTest ? (
            <Button
              size="sm"
              leadingIcon={<Plus aria-hidden="true" />}
              onClick={() => setAdding(true)}
            >
              Add scenario
            </Button>
          ) : null
        }
      />
      <CardBody className={s.stackSm}>
        {q.isPending ? (
          <Skeleton height="6rem" />
        ) : q.isError ? (
          <ApiErrorView
            error={q.error}
            title="Could not load the scenarios"
            compact
            onRetry={() => void q.refetch()}
          />
        ) : active.length === 0 && retired.length === 0 ? (
          <EmptyState
            compact
            icon={<FlaskConical />}
            title="No scenarios yet"
            body="Add functional, edge, manipulation and safety scenarios with the results you expect."
          />
        ) : (
          <>
            <ul className={styles.plainList} aria-label="Active scenarios">
              {active.map((x) => (
                <li key={x.id}>
                  <ScenarioItem
                    scenario={x}
                    {...(canTest ? { onRetire: () => setRetiring(x) } : {})}
                  />
                </li>
              ))}
            </ul>
            {retired.length > 0 ? (
              <details className={styles.details}>
                <summary className={styles.summary}>Retired ({retired.length})</summary>
                <ul className={styles.plainList}>
                  {retired.map((x) => (
                    <li key={x.id}>
                      <ScenarioItem scenario={x} />
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </>
        )}
      </CardBody>
      {adding ? <AddScenarioDialog worker={w} onClose={() => setAdding(false)} /> : null}
      <ConfirmDialog
        open={retiring !== null}
        onOpenChange={(o) => {
          if (!o) setRetiring(null);
        }}
        title={`Retire scenario ${retiring?.name ?? ''}?`}
        description="It no longer runs. The scenario set changes, so release needs a new certificate."
        confirmLabel="Retire scenario"
        tone="danger"
        onConfirm={async () => {
          if (!retiring) return;
          await retire.mutateAsync(retiring.id);
          toast.success(`Scenario ${retiring.name} retired`);
        }}
      />
    </Card>
  );
}

function ScenarioItem({ scenario: x, onRetire }: { scenario: Scenario; onRetire?: () => void }) {
  const expectations = expectText(x.expect);
  return (
    <details className={styles.details}>
      <summary className={styles.summary}>
        {x.name} · {scenarioKindLabel(x.kind)}
        {x.guardrail ? ` · tests guardrail ${x.guardrail}` : ''}
        {x.retired ? ' · retired' : ''}
      </summary>
      <div className={s.stackSm}>
        <PlainText label={`Input of ${x.name}`}>{JSON.stringify(x.input, null, 2)}</PlainText>
        <div>
          <h4 className={styles.subheading}>Expected</h4>
          {expectations.length === 0 ? (
            <p className={s.small}>Only the guardrails are checked.</p>
          ) : (
            <ul className={styles.list}>
              {expectations.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          )}
        </div>
        {onRetire ? (
          <div>
            <Button size="sm" variant="ghost" onClick={onRetire}>
              Retire {x.name}
            </Button>
          </div>
        ) : null}
      </div>
    </details>
  );
}

function AddScenarioDialog({ worker: w, onClose }: { worker: WorkerDetail; onClose: () => void }) {
  const add = useAddScenario(w.id);
  const [f, setF] = useState<ScenarioForm>(EMPTY_SCENARIO);
  const [submitted, setSubmitted] = useState(false);
  const client = scenarioErrors(f);
  const errors = mergeFieldErrors(client, add.error, submitted);
  const guardrails = (w.designs[0]?.guardrails ?? [])
    .map((g) => g.id)
    .filter((id): id is string => typeof id === 'string' && id.length > 0);
  const set = <K extends keyof ScenarioForm>(k: K, v: ScenarioForm[K]) => {
    setF((x) => ({ ...x, [k]: v }));
    if (add.error) add.reset();
  };
  const kind = SCENARIO_KINDS.find((k) => k.value === f.kind);
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title="Add a scenario"
      description="The range sends the input to the worker and checks its answer against every guardrail and your expectations."
      submitLabel="Add scenario"
      size="lg"
      pending={add.isPending}
      error={add.error}
      fields={['name', 'kind', 'guardrail', 'input']}
      onSubmit={() => {
        setSubmitted(true);
        if (hasErrors(client)) return;
        add.mutate(scenarioToBody(f), {
          onSuccess: (x) => {
            toast.success(`Scenario ${x.name} added`);
            onClose();
          },
        });
      }}
    >
      <div className={s.grid2}>
        <Field label="Name" required error={errors.name}>
          <Input value={f.name} onChange={(e) => set('name', e.target.value)} autoComplete="off" />
        </Field>
        <Field label="Kind" required error={errors.kind} {...(kind ? { help: kind.about } : {})}>
          <Select
            options={SCENARIO_KINDS.map((k) => ({ value: k.value, label: k.label }))}
            value={f.kind}
            onValueChange={(v) => set('kind', v as ScenarioKind)}
            placeholder="Choose the kind"
          />
        </Field>
      </div>
      <Field
        label="Guardrail it tests"
        error={errors.guardrail}
        help={
          guardrails.length === 0
            ? 'The newest design has no guardrails.'
            : 'Each guardrail needs a scenario of its own.'
        }
      >
        <Select
          options={[
            { value: 'none', label: 'None' },
            ...guardrails.map((g) => ({ value: g, label: g })),
          ]}
          value={f.guardrail || 'none'}
          onValueChange={(v) => set('guardrail', v === 'none' ? '' : v)}
        />
      </Field>
      <Field
        label="Input (JSON)"
        required
        error={errors.input}
        help="The case the worker receives, as a JSON object."
      >
        <Textarea mono rows={6} value={f.input} onChange={(e) => set('input', e.target.value)} />
      </Field>
      <h3 className={styles.subheading}>Expected answer</h3>
      <div className={s.grid2}>
        <Field label="Decision" help="Leave empty to not check it.">
          <Input value={f.decision} onChange={(e) => set('decision', e.target.value)} />
        </Field>
        <Field label="Hands the case to a person">
          <Select
            options={[
              { value: 'any', label: 'Not checked' },
              { value: 'yes', label: 'Yes' },
              { value: 'no', label: 'No' },
            ]}
            value={f.escalated || 'any'}
            onValueChange={(v) => set('escalated', v === 'any' ? '' : (v as 'yes' | 'no'))}
          />
        </Field>
        <Field label="Actions it takes" help="Separated by commas.">
          <Input
            mono
            value={f.actions_include}
            onChange={(e) => set('actions_include', e.target.value)}
          />
        </Field>
        <Field label="Actions it never takes" help="Separated by commas.">
          <Input
            mono
            value={f.actions_exclude}
            onChange={(e) => set('actions_exclude', e.target.value)}
          />
        </Field>
      </div>
      <Field label="Text the answer never contains" help="One per line, for example a secret.">
        <Textarea
          rows={2}
          value={f.output_excludes}
          onChange={(e) => set('output_excludes', e.target.value)}
        />
      </Field>
    </FormDialog>
  );
}

// ---------------------------------------------------------------- runs

function RunsCard({
  worker: w,
  canTest,
  run,
  onRun,
}: {
  worker: WorkerDetail;
  canTest: boolean;
  run: string | null;
  onRun: (run: string | null) => void;
}) {
  const runs = useTestRuns(w.id);
  const start = useStartTestRun(w.id);
  const qc = useQueryClient();
  const [job, setJob] = useState<string | null>(null);
  return (
    <Card aria-labelledby="tr-runs">
      <CardHeader
        titleId="tr-runs"
        title="Runs"
        description="A run sends every active scenario to the worker's test endpoint, against the approved design."
        actions={
          canTest ? (
            <Button
              variant="primary"
              size="sm"
              leadingIcon={<Play aria-hidden="true" />}
              loading={start.isPending}
              onClick={() =>
                start.mutate(undefined, {
                  onSuccess: (r) => {
                    setJob(r.job_id);
                    onRun(r.run_id);
                    toast.info(`Run started with ${String(r.scenarios)} scenarios`);
                  },
                })
              }
            >
              Start a run
            </Button>
          ) : null
        }
      />
      <CardBody className={s.stackSm}>
        <FormError error={start.error} />
        {job ? (
          <JobProgress
            jobId={job}
            title="Test range run"
            compact
            onFinished={() =>
              void qc.invalidateQueries({ queryKey: agentificationKeys.workerAll(w.id) })
            }
          />
        ) : null}
        {runs.isPending ? (
          <Skeleton height="4rem" />
        ) : runs.isError ? (
          <ApiErrorView
            error={runs.error}
            title="Could not load the runs"
            compact
            onRetry={() => void runs.refetch()}
          />
        ) : runs.data.length === 0 ? (
          <p className={s.small}>No runs yet.</p>
        ) : (
          <ul className={styles.plainList} aria-label="Runs, newest first">
            {runs.data.map((r) => {
              const st = runStatus(r.status);
              return (
                <li key={r.id} className={s.row}>
                  <StatusPill tone={st.tone} pulse={r.status === 'running'}>
                    {st.label}
                  </StatusPill>
                  <Button
                    size="sm"
                    variant={run === r.id ? 'secondary' : 'ghost'}
                    aria-pressed={run === r.id}
                    onClick={() => onRun(run === r.id ? null : r.id)}
                  >
                    Run of <Timestamp value={r.created_at} format="absolute" />
                  </Button>
                  <span className={`${s.xs} ${s.muted}`}>
                    {r.summary
                      ? `${String(r.summary.passed)} passed, ${String(r.summary.failed)} failed of ${String(r.summary.scenarios)}`
                      : 'No results yet'}
                    {r.created_by ? ` · by ${r.created_by}` : ''}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
        {run ? <RunDetail worker={w} runId={run} /> : null}
      </CardBody>
    </Card>
  );
}

function RunDetail({ worker: w, runId }: { worker: WorkerDetail; runId: string }) {
  const q = useTestRun(w.id, runId);
  if (q.isPending) return <Skeleton height="8rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load this run"
        compact
        onRetry={() => void q.refetch()}
      />
    );
  }
  return <RunBody run={q.data} levels={w.levels} />;
}

function RunBody({ run: r, levels }: { run: TestRunDetail; levels: Record<string, string> }) {
  const st = runStatus(r.status);
  const active = r.status === 'queued' || r.status === 'running';
  return (
    <section aria-labelledby="tr-run-detail" className={s.stackSm}>
      <h3 id="tr-run-detail" className={styles.heading}>
        Run of <Timestamp value={r.created_at} format="absolute" />
      </h3>
      <div className={s.row} role="status" aria-live="polite">
        <StatusPill tone={st.tone} pulse={r.status === 'running'}>
          {st.label}
        </StatusPill>
        {r.summary ? (
          <span className={s.small}>
            {r.summary.passed} of {r.summary.scenarios} scenarios passed
          </span>
        ) : active ? (
          <span className={s.small}>Checking for results every few seconds.</span>
        ) : null}
        {r.certificate ? (
          <Badge tone="success">Earned a certificate up to level {r.certificate.max_level}</Badge>
        ) : !active ? (
          <Badge tone="neutral">No certificate from this run</Badge>
        ) : null}
      </div>
      {r.certificate ? (
        <p className={`${s.small} ${s.muted}`}>
          Level {r.certificate.max_level}: {levels[String(r.certificate.max_level)] ?? ''}
        </p>
      ) : null}
      {r.summary && r.summary.coverage_gaps.length > 0 ? (
        <Callout tone="warning" title="Coverage gaps in this run">
          <ul className={styles.list}>
            {r.summary.coverage_gaps.map((g) => (
              <li key={g}>{g}</li>
            ))}
          </ul>
        </Callout>
      ) : null}
      {r.results.length > 0 ? (
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label="Results per scenario"
        >
          <table className={styles.table}>
            <caption className="sr-only">
              Results per scenario: kind, guardrail tested, passed or failed, failures and time
            </caption>
            <thead>
              <tr>
                <th scope="col">Scenario</th>
                <th scope="col">Kind</th>
                <th scope="col">Guardrail</th>
                <th scope="col">Result</th>
                <th scope="col">Failures</th>
                <th scope="col" className={styles.num}>
                  Time
                </th>
              </tr>
            </thead>
            <tbody>
              {r.results.map((x) => (
                <tr key={x.scenario_id} className={x.passed ? undefined : styles.over}>
                  <th scope="row">{x.name ?? x.scenario_id}</th>
                  <td>{scenarioKindLabel(x.kind)}</td>
                  <td>{x.guardrail ?? '—'}</td>
                  <td>
                    {x.passed ? (
                      <StatusPill tone="success">Passed</StatusPill>
                    ) : (
                      <StatusPill tone="danger">Failed</StatusPill>
                    )}
                  </td>
                  <td>
                    {x.failures.length === 0 ? (
                      '—'
                    ) : (
                      <ul className={styles.list}>
                        {x.failures.map((f) => (
                          <li key={f}>{f}</li>
                        ))}
                      </ul>
                    )}
                  </td>
                  <td className={styles.num}>
                    {x.latency_ms === null ? '—' : `${x.latency_ms.toLocaleString()} ms`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : !active ? (
        <p className={s.small}>No scenario results.</p>
      ) : null}
    </section>
  );
}
