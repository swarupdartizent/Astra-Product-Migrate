import { Link, useNavigate } from '@tanstack/react-router';
import { Bot, ListOrdered } from 'lucide-react';
import { useState } from 'react';
import { useCandidates, useCreateWorker, useEligibleOwners } from '@/api/agentification';
import type { Candidate, CandidateThresholds } from '@/api/agentification-types';
import type { Project } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormDialog } from '@/app/FormDialog';
import { hasErrors, mergeFieldErrors } from '@/lib/forms';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  EmptyState,
  Field,
  Input,
  Select,
  Skeleton,
  StatusPill,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import { bandText, factorScore, num, workerErrors } from './model';
import styles from './Agentification.module.css';

/**
 * Candidates (E20.F1.S1): workflows ranked for agentification. Each of the six factor scores shows
 * its evidence; a factor without evidence is not scored and says why.
 */
export function CandidatesView({ project }: { project: Project }) {
  const q = useCandidates(project.id);
  const canDesign = project.permissions.includes('worker:design');
  const [creating, setCreating] = useState<Candidate | null>(null);
  if (q.isPending) return <Skeleton height="16rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load the candidates"
        onRetry={() => void q.refetch()}
        retrying={q.isFetching}
      />
    );
  }
  const { candidates, thresholds } = q.data;
  return (
    <div className={s.stack}>
      <HowScored thresholds={thresholds} />
      {candidates.length === 0 ? (
        <EmptyState
          icon={<ListOrdered />}
          title="No candidates yet"
          body="Candidates are the workflows rebuilt from imported process logs. Import a process log on a source connection of this project."
        />
      ) : (
        <ol className={styles.plainList} aria-label="Candidates, best first">
          {candidates.map((c) => (
            <li key={c.process}>
              <CandidateCard
                project={project}
                candidate={c}
                minScored={thresholds.min_scored}
                {...(canDesign ? { onCreate: () => setCreating(c) } : {})}
              />
            </li>
          ))}
        </ol>
      )}
      {creating ? (
        <CreateWorkerDialog
          project={project}
          candidate={creating}
          onClose={() => setCreating(null)}
        />
      ) : null}
    </div>
  );
}

function HowScored({ thresholds: t }: { thresholds: CandidateThresholds }) {
  return (
    <details className={styles.details}>
      <summary className={styles.summary}>How candidates are scored</summary>
      <div className={s.stackSm}>
        <p className={s.small}>
          Each factor scores 1 to 5 from fixed thresholds. The total is the mean of the scored
          factors × 20 (0 to 100). A factor without evidence is not scored and does not count. Fewer
          than {t.min_scored} scored factors is partial evidence and ranks after every candidate
          with full evidence. The thresholds are starting values, not fitted to outcomes yet.
        </p>
        <ul className={styles.list}>
          <li>Volume, cases a month: {bandText(t.volume)} · fewer: 1</li>
          <li>Effort, person-hours a month: {bandText(t.effort)}</li>
          <li>
            Rule clarity, cases on the 3 most common paths:{' '}
            {bandText(t.rule_clarity, { share: true })}
          </li>
          <li>Data, fields filled: {bandText(t.data, { share: true })}</li>
          <li>
            Risk, rework rate (lower is better): {bandText(t.risk, { share: true, atMost: true })}
          </li>
          <li>Value, effort × rule clarity in person-hours a month: {bandText(t.value)}</li>
        </ul>
      </div>
    </details>
  );
}

function CandidateCard({
  project,
  candidate: c,
  minScored,
  onCreate,
}: {
  project: Project;
  candidate: Candidate;
  minScored: number;
  onCreate?: () => void;
}) {
  const id = `cand-${String(c.rank)}`;
  return (
    <Card aria-labelledby={id}>
      <CardHeader
        titleId={id}
        title={`${String(c.rank)}. ${c.process}`}
        description={`${c.cases.toLocaleString()} cases, ${num(c.cases_per_month)} a month`}
        actions={
          <span className={s.row}>
            <span className={styles.total}>
              <span className="sr-only">Total </span>
              {c.total}
              <span className={`${s.small} ${s.muted}`}> / 100</span>
            </span>
            {c.partial ? (
              <Badge tone="warning">Partial evidence: {c.scored} of 6 factors scored</Badge>
            ) : null}
          </span>
        }
      />
      <CardBody className={s.stackSm}>
        {c.partial ? (
          <p className={s.small}>
            Fewer than {minScored} factors have evidence, so this total is not comparable and ranks
            after candidates with full evidence.
          </p>
        ) : null}
        <dl className={styles.factors}>
          {c.factors.map((f) => (
            <div key={f.factor} style={{ display: 'contents' }}>
              <dt>{f.title}</dt>
              <dd>
                {f.score === null ? (
                  <Badge tone="neutral">Not scored</Badge>
                ) : (
                  <StatusPill tone={f.score >= 4 ? 'success' : f.score >= 3 ? 'info' : 'warning'}>
                    {factorScore(f)}
                  </StatusPill>
                )}
              </dd>
              <dd className={styles.factorEvidence}>{f.evidence}</dd>
            </div>
          ))}
        </dl>
        <div className={s.row}>
          {c.worker_id ? (
            <Link
              to="/digital-workers/$workerId"
              params={{ workerId: c.worker_id }}
              className={s.cellLink}
            >
              Open its Digital Worker
            </Link>
          ) : onCreate ? (
            <Button leadingIcon={<Bot aria-hidden="true" />} onClick={onCreate}>
              Create a Digital Worker
            </Button>
          ) : (
            <span className={`${s.small} ${s.muted}`}>
              No Digital Worker yet. People who design workers on {project.name} can create one.
            </span>
          )}
        </div>
      </CardBody>
    </Card>
  );
}

function CreateWorkerDialog({
  project,
  candidate,
  onClose,
}: {
  project: Project;
  candidate: Candidate;
  onClose: () => void;
}) {
  const owners = useEligibleOwners(project.id);
  const create = useCreateWorker(project.id);
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [ownerId, setOwnerId] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const client = workerErrors(name, ownerId);
  const errors = mergeFieldErrors(client, create.error, submitted);
  const list = owners.data ?? [];
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title="Create a Digital Worker"
      description={`From the workflow ${candidate.process}. Its candidate score is kept with the worker.`}
      submitLabel="Create worker"
      pending={create.isPending}
      error={create.error}
      fields={['name', 'owner_id']}
      onSubmit={() => {
        setSubmitted(true);
        if (hasErrors(client)) return;
        create.mutate(
          { name: name.trim(), process: candidate.process, owner_id: ownerId },
          {
            onSuccess: (w) => {
              toast.success(`Digital Worker ${w.name} created`, {
                description: 'Design it next.',
              });
              onClose();
              void navigate({
                to: '/digital-workers/$workerId',
                params: { workerId: w.id },
                search: { tab: 'design' },
              });
            },
          },
        );
      }}
    >
      <Field label="Name" error={errors.name} required>
        <Input value={name} onChange={(e) => setName(e.target.value)} autoComplete="off" />
      </Field>
      <Field
        label="Owner"
        required
        help="The named person who receives this worker's alerts in production. Only people who can operate Digital Workers on this project can own one."
        error={
          errors.owner_id ??
          (owners.isError ? 'The people who can own a worker could not be listed.' : undefined)
        }
      >
        <Select
          options={list.map((o) => ({ value: o.id, label: `${o.name} (${o.email})` }))}
          value={ownerId}
          onValueChange={setOwnerId}
          placeholder={
            owners.isPending
              ? 'Loading…'
              : list.length === 0
                ? 'Nobody can operate workers on this project yet'
                : 'Choose the owner'
          }
          disabled={list.length === 0}
        />
      </Field>
    </FormDialog>
  );
}
