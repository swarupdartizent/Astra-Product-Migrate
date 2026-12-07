import { Link } from '@tanstack/react-router';
import { Layers } from 'lucide-react';
import { useState } from 'react';
import {
  useBuildBatch,
  useCheckSample,
  useDecideBatch,
  useMemoryBatch,
  useMemoryBatches,
} from '@/api/learning';
import type {
  MemoryBatch,
  MemoryBatchDetail,
  SamplePattern,
  SharingAgreement,
} from '@/api/learning-types';
import { useTenants } from '@/api/tenancy';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormDialog } from '@/app/FormDialog';
import { FormError } from '@/app/FormError';
import { mergeFieldErrors } from '@/lib/forms';
import {
  Badge,
  Button,
  Callout,
  Card,
  CardBody,
  CardHeader,
  EmptyState,
  Field,
  RadioCards,
  Select,
  Skeleton,
  StatusPill,
  Textarea,
  Timestamp,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import { batchStatus, humanize, noteError, promoteState, sharingAllowed } from './model';
import styles from './Learning.module.css';

export interface MemoryBatchesViewProps {
  tenantId: string | null;
  batchId: string | null;
  onSelect: (next: { tenant?: string; batch?: string }) => void;
}

/**
 * Shared-memory batches of one customer (E21.F1.S2). A curator builds a batch of anonymised
 * patterns, checks every sampled pattern, then promotes or rejects the batch.
 */
export function MemoryBatchesView({ tenantId, batchId, onSelect }: MemoryBatchesViewProps) {
  const tenants = useTenants();
  const list = (tenants.data ?? []).filter((t) => t.status !== 'deleted');
  return (
    <div className={s.stack}>
      <Field
        label="Customer (tenant)"
        help="Batches are built per customer, and only when the customer's contract allows sharing."
        error={tenants.isError ? 'The tenants could not be listed.' : undefined}
      >
        <Select
          options={list.map((t) => ({ value: t.id, label: t.name }))}
          value={tenantId ?? ''}
          onValueChange={(v) => onSelect({ tenant: v })}
          placeholder={
            tenants.isPending
              ? 'Loading…'
              : list.length === 0
                ? 'No tenants yet'
                : 'Choose a tenant'
          }
          disabled={list.length === 0}
        />
      </Field>
      {tenantId ? (
        <TenantBatches tenantId={tenantId} batchId={batchId} onSelect={onSelect} />
      ) : (
        <EmptyState
          icon={<Layers />}
          title="Choose a tenant"
          body="Pick a customer to see its sharing contract and its shared-memory batches."
        />
      )}
    </div>
  );
}

function TenantBatches({
  tenantId,
  batchId,
  onSelect,
}: {
  tenantId: string;
  batchId: string | null;
  onSelect: MemoryBatchesViewProps['onSelect'];
}) {
  const q = useMemoryBatches(tenantId);
  const build = useBuildBatch(tenantId);
  if (q.isPending) return <Skeleton height="10rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load the batches"
        onRetry={() => void q.refetch()}
        retrying={q.isFetching}
      />
    );
  }
  const { agreement, batches } = q.data;
  const allowed = sharingAllowed(agreement);
  return (
    <div className={s.stack}>
      <AgreementSummary tenantId={tenantId} agreement={agreement} />
      <div className={s.row}>
        <Button
          variant="primary"
          loading={build.isPending}
          disabled={!allowed}
          aria-describedby={allowed ? undefined : 'build-unavailable'}
          onClick={() =>
            build.mutate(undefined, {
              onSuccess: (b) => {
                toast.success('Batch built', {
                  description: `${String(b.patterns)} patterns; check the ${String(b.sample.length)} sampled.`,
                });
                onSelect({ tenant: tenantId, batch: b.id });
              },
            })
          }
        >
          Build a batch
        </Button>
        {!allowed ? (
          <span id="build-unavailable" className={`${s.small} ${s.muted}`}>
            Unavailable: sharing is off for this customer.
          </span>
        ) : null}
      </div>
      {build.error ? <FormError error={build.error} /> : null}
      {batches.length === 0 ? (
        <EmptyState
          compact
          icon={<Layers />}
          title="No batches yet"
          body={
            allowed
              ? 'Build a batch to collect anonymised patterns from this customer’s decided review items.'
              : 'Sharing is off for this customer, so no batch can be built.'
          }
        />
      ) : (
        <div className={styles.layout}>
          <ul className={styles.plainList} aria-label="Batches, newest first">
            {batches.map((b) => (
              <li key={b.id}>
                <BatchButton
                  batch={b}
                  current={b.id === batchId}
                  onClick={() => onSelect({ tenant: tenantId, batch: b.id })}
                />
              </li>
            ))}
          </ul>
          {batchId ? (
            <BatchDetail batchId={batchId} agreement={agreement} />
          ) : (
            <p className={`${s.small} ${s.muted}`}>Choose a batch to check its sample.</p>
          )}
        </div>
      )}
    </div>
  );
}

function AgreementSummary({
  tenantId,
  agreement,
}: {
  tenantId: string;
  agreement: SharingAgreement | null;
}) {
  const link = (
    <Link
      to="/tenants/$tenantId"
      params={{ tenantId }}
      search={{ tab: 'sharing' }}
      className={s.cellLink}
    >
      See the sharing contract
    </Link>
  );
  if (!agreement) {
    return (
      <Callout tone="info" title="Sharing is off" action={link}>
        No contract record exists for this customer.
      </Callout>
    );
  }
  return (
    <Callout
      tone={agreement.allowed ? 'success' : 'info'}
      title={agreement.allowed ? 'The contract allows sharing' : 'Sharing is off'}
      action={link}
    >
      Latest record: {agreement.reference}, recorded{' '}
      <Timestamp value={agreement.recorded_at} format="absolute" />
      {agreement.recorded_by ? ` by ${agreement.recorded_by}` : ''}.
    </Callout>
  );
}

function BatchButton({
  batch: b,
  current,
  onClick,
}: {
  batch: MemoryBatch;
  current: boolean;
  onClick: () => void;
}) {
  const st = batchStatus(b.status);
  return (
    <button
      type="button"
      className={styles.choiceButton}
      aria-current={current ? 'true' : undefined}
      onClick={onClick}
    >
      <span className={s.row}>
        <StatusPill tone={st.tone}>{st.label}</StatusPill>
      </span>
      <span className={s.small}>
        Built <Timestamp value={b.built_at} /> by {b.built_by ?? 'unknown person'}
      </span>
      <span className={`${s.xs} ${s.muted}`}>
        {b.patterns} patterns · {b.checked} of {b.sample.length} sampled checked
      </span>
    </button>
  );
}

function BatchDetail({
  batchId,
  agreement,
}: {
  batchId: string;
  agreement: SharingAgreement | null;
}) {
  const q = useMemoryBatch(batchId);
  const [checking, setChecking] = useState<SamplePattern | null>(null);
  const [deciding, setDeciding] = useState<'promote' | 'reject' | null>(null);
  if (q.isPending) return <Skeleton height="16rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load the batch"
        onRetry={() => void q.refetch()}
        retrying={q.isFetching}
      />
    );
  }
  const b = q.data;
  const st = batchStatus(b.status);
  const promote = promoteState(b, agreement);
  const open = b.status === 'sampling';
  return (
    <Card aria-labelledby="batch-title">
      <CardHeader
        titleId="batch-title"
        title="Sampled patterns"
        description={`${String(b.sample.length)} of the batch's ${String(b.patterns)} patterns were picked for a person to check. Promote shares every pattern of the batch.`}
        actions={<StatusPill tone={st.tone}>{st.label}</StatusPill>}
      />
      <CardBody className={s.stack}>
        <p className={s.small} role="status">
          {b.checked} of {b.sample.length} sampled patterns checked.
        </p>
        <ol className={styles.plainList} aria-label="Sampled patterns">
          {b.sample_patterns.map((sp) => (
            <li key={sp.index}>
              <PatternCard
                sample={sp}
                {...(open && sp.check === null ? { onCheck: () => setChecking(sp) } : {})}
              />
            </li>
          ))}
        </ol>
        {open ? (
          <div className={s.stackSm}>
            <div className={s.row}>
              <Button
                variant="primary"
                disabled={!promote.can}
                aria-describedby={promote.reason ? 'promote-unavailable' : undefined}
                onClick={() => setDeciding('promote')}
              >
                Promote…
              </Button>
              <Button variant="secondary" onClick={() => setDeciding('reject')}>
                Reject…
              </Button>
            </div>
            {promote.reason ? (
              <p id="promote-unavailable" className={`${s.small} ${s.muted}`}>
                Promote is unavailable: {promote.reason}
              </p>
            ) : null}
          </div>
        ) : (
          <p className={s.small}>
            {st.label} by {b.decided_by ?? 'unknown person'}
            {b.decided_at ? (
              <>
                {' '}
                <Timestamp value={b.decided_at} />
              </>
            ) : null}
            {b.decision_note ? `: ${b.decision_note}` : '.'}
          </p>
        )}
      </CardBody>
      {checking ? (
        <CheckDialog batch={b} sample={checking} onClose={() => setChecking(null)} />
      ) : null}
      {deciding ? (
        <DecideBatchDialog batch={b} action={deciding} onClose={() => setDeciding(null)} />
      ) : null}
    </Card>
  );
}

function PatternCard({ sample, onCheck }: { sample: SamplePattern; onCheck?: () => void }) {
  const p = sample.pattern;
  const id = `pattern-${String(sample.index)}`;
  return (
    <article className={styles.item} aria-labelledby={id}>
      <div className={styles.itemHead}>
        <h3 id={id} className={styles.itemTitle}>
          Pattern {sample.index + 1}: {humanize(p.subject_type)}
        </h3>
        {sample.check === null ? (
          <Badge tone="warning">Not checked</Badge>
        ) : sample.check.clean ? (
          <StatusPill tone="success">Clean</StatusPill>
        ) : (
          <StatusPill tone="danger">Not clean</StatusPill>
        )}
      </div>
      <dl className={styles.facts}>
        <dt>Kind</dt>
        <dd>{humanize(p.kind)}</dd>
        <dt>Evidence pattern</dt>
        <dd>{p.pattern_key}</dd>
        <dt>Chosen</dt>
        <dd>{p.chosen}</dd>
        <dt>Options</dt>
        <dd>{p.options.join(' · ') || '—'}</dd>
        <dt>Decisions behind it</dt>
        <dd>{p.decisions}</dd>
        {sample.check ? (
          <>
            <dt>Checked by</dt>
            <dd>
              {sample.check.checked_by ?? 'Unknown person'}
              {sample.check.note ? `: ${sample.check.note}` : ''}
            </dd>
          </>
        ) : null}
      </dl>
      {onCheck ? (
        <div className={s.row}>
          <Button size="sm" variant="secondary" onClick={onCheck}>
            Check pattern {sample.index + 1}…
          </Button>
        </div>
      ) : null}
    </article>
  );
}

function CheckDialog({
  batch,
  sample,
  onClose,
}: {
  batch: MemoryBatchDetail;
  sample: SamplePattern;
  onClose: () => void;
}) {
  const check = useCheckSample(batch.id);
  const [clean, setClean] = useState<'yes' | 'no' | ''>('');
  const [note, setNote] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const client = {
    clean: clean ? undefined : 'Say whether the pattern is clean.',
    note:
      clean === 'no'
        ? noteError(note, 'Say what is wrong with the pattern')
        : note.length > 2000
          ? 'Keep the note to 2,000 characters.'
          : undefined,
  };
  const errors = mergeFieldErrors(client, check.error, submitted);
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title={`Check pattern ${String(sample.index + 1)}`}
      description="Clean means it names no customer, person, project, connection or value that could identify them. A check cannot be changed once recorded."
      submitLabel="Record check"
      pending={check.isPending}
      error={check.error}
      fields={['clean', 'note']}
      onSubmit={() => {
        setSubmitted(true);
        if (client.clean || client.note) return;
        const trimmed = note.trim();
        check.mutate(
          { index: sample.index, clean: clean === 'yes', note: trimmed || null },
          {
            onSuccess: () => {
              toast.success(`Pattern ${String(sample.index + 1)} checked`);
              onClose();
            },
          },
        );
      }}
    >
      <dl className={styles.facts}>
        <dt>Subject</dt>
        <dd>{humanize(sample.pattern.subject_type)}</dd>
        <dt>Evidence pattern</dt>
        <dd>{sample.pattern.pattern_key}</dd>
        <dt>Chosen</dt>
        <dd>{sample.pattern.chosen}</dd>
        <dt>Options</dt>
        <dd>{sample.pattern.options.join(' · ') || '—'}</dd>
      </dl>
      <RadioCards
        legend="Is this pattern clean?"
        options={[
          { value: 'yes', label: 'Clean', description: 'Nothing in it identifies the customer.' },
          {
            value: 'no',
            label: 'Not clean',
            description: 'Something identifies the customer. The batch can then only be rejected.',
          },
        ]}
        value={clean}
        onValueChange={setClean}
        error={errors.clean}
      />
      <Field
        label="Note"
        help={clean === 'no' ? 'Required: say what is wrong.' : 'Optional.'}
        error={errors.note}
        required={clean === 'no'}
      >
        <Textarea
          rows={3}
          value={note}
          onChange={(e) => {
            setNote(e.target.value);
            if (check.error) check.reset();
          }}
          maxLength={2000}
        />
      </Field>
    </FormDialog>
  );
}

function DecideBatchDialog({
  batch,
  action,
  onClose,
}: {
  batch: MemoryBatchDetail;
  action: 'promote' | 'reject';
  onClose: () => void;
}) {
  const decide = useDecideBatch(batch.id);
  const [note, setNote] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const client = { note: noteError(note) };
  const errors = mergeFieldErrors(client, decide.error, submitted);
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title={action === 'promote' ? 'Promote the batch' : 'Reject the batch'}
      description={
        action === 'promote'
          ? `All ${String(batch.patterns)} patterns become shared memory, with no customer attached. This cannot be undone.`
          : 'Nothing from this batch is shared. This cannot be undone.'
      }
      submitLabel={action === 'promote' ? 'Promote' : 'Reject'}
      tone={action === 'promote' ? 'default' : 'danger'}
      pending={decide.isPending}
      error={decide.error}
      fields={['note']}
      onSubmit={() => {
        setSubmitted(true);
        if (client.note) return;
        decide.mutate(
          { action, note: note.trim() },
          {
            onSuccess: () => {
              toast.success(action === 'promote' ? 'Batch promoted' : 'Batch rejected');
              onClose();
            },
          },
        );
      }}
    >
      <Field label="Note" help="Why you decided this." error={errors.note} required>
        <Textarea
          rows={3}
          value={note}
          onChange={(e) => {
            setNote(e.target.value);
            if (decide.error) decide.reset();
          }}
          maxLength={2000}
        />
      </Field>
    </FormDialog>
  );
}
