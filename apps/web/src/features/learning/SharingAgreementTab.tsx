import { useState, type SyntheticEvent } from 'react';
import { useRecordSharingAgreement, useSharingAgreement } from '@/api/learning';
import type { Tenant } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormError } from '@/app/FormError';
import { hasErrors, mergeFieldErrors } from '@/lib/forms';
import {
  Button,
  Callout,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  Field,
  Input,
  KeyValueList,
  RadioCards,
  Skeleton,
  StatusPill,
  Textarea,
  Timestamp,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import { can } from '../tenants/model';
import { agreementErrors, sharingAllowed, type AgreementForm } from './model';

const FIELDS = ['allowed', 'reference', 'note'] as const;
const EMPTY: AgreementForm = { allowed: '', reference: '', note: '' };

/**
 * The customer's sharing contract (E21.F1.S2): whether anonymised patterns from this tenant's
 * decided review items may be shared with other customers. Sharing is off until a record allows
 * it. Every record is kept; the latest one applies.
 */
export function SharingAgreementTab({ tenant }: { tenant: Tenant }) {
  const q = useSharingAgreement(tenant.id);
  const editable = can(tenant, 'tenant:update_policy');
  return (
    <div className={s.stack}>
      <Card aria-labelledby="sharing-title">
        <CardHeader
          titleId="sharing-title"
          title="Sharing contract"
          description="Whether anonymised patterns from this customer's decided review items may help other customers."
        />
        <CardBody className={s.stackSm}>
          {q.isPending ? (
            <Skeleton height="5rem" />
          ) : q.isError ? (
            <ApiErrorView
              error={q.error}
              title="Could not load the sharing contract"
              onRetry={() => void q.refetch()}
              retrying={q.isFetching}
              compact
              headingLevel={3}
            />
          ) : q.data.agreement === null ? (
            <Callout tone="info" title="Sharing is off">
              No contract record exists for this customer, so nothing is shared. Sharing starts only
              when someone records that the contract allows it.
            </Callout>
          ) : (
            <>
              {sharingAllowed(q.data.agreement) ? (
                <Callout tone="success" title="Sharing is allowed">
                  Curators may build batches of anonymised patterns from this customer. Each batch
                  is shared only after a person checks a sample of it.
                </Callout>
              ) : (
                <Callout tone="info" title="Sharing is off">
                  The latest contract record does not allow sharing, so nothing is shared.
                </Callout>
              )}
              <KeyValueList
                items={[
                  {
                    key: 'allowed',
                    label: 'Contract allows sharing',
                    value: (
                      <StatusPill tone={q.data.agreement.allowed ? 'success' : 'neutral'}>
                        {q.data.agreement.allowed ? 'Yes' : 'No'}
                      </StatusPill>
                    ),
                  },
                  {
                    key: 'reference',
                    label: 'Contract reference',
                    value: q.data.agreement.reference,
                  },
                  { key: 'note', label: 'Note', value: q.data.agreement.note },
                  {
                    key: 'by',
                    label: 'Recorded by',
                    value: q.data.agreement.recorded_by ?? 'Unknown person',
                  },
                  {
                    key: 'at',
                    label: 'Recorded',
                    value: <Timestamp value={q.data.agreement.recorded_at} format="absolute" />,
                  },
                ]}
              />
            </>
          )}
          <p className={`${s.small} ${s.muted}`}>
            Shared patterns never name the customer, its projects or its connections: e-mail
            addresses, quoted values, numbers and identifier-like words are removed first.
          </p>
        </CardBody>
      </Card>
      {editable ? (
        <RecordAgreementCard tenant={tenant} />
      ) : (
        <p className={`${s.small} ${s.muted}`}>
          People who can update this tenant&apos;s policy record what the contract says.
        </p>
      )}
    </div>
  );
}

function RecordAgreementCard({ tenant }: { tenant: Tenant }) {
  const record = useRecordSharingAgreement(tenant.id);
  const [form, setForm] = useState<AgreementForm>(EMPTY);
  const [submitted, setSubmitted] = useState(false);
  const client = agreementErrors(form);
  const errors = mergeFieldErrors(client, record.error, submitted);

  function set<K extends keyof AgreementForm>(key: K, value: AgreementForm[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
    if (record.error) record.reset();
  }

  function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitted(true);
    if (hasErrors(client)) return;
    const note = form.note.trim();
    record.mutate(
      { allowed: form.allowed === 'yes', reference: form.reference.trim(), note: note || null },
      {
        onSuccess: (out) => {
          toast.success('Contract record saved', {
            description: out.agreement?.allowed
              ? 'Sharing is allowed from now on.'
              : 'Sharing is off from now on.',
          });
          setForm(EMPTY);
          setSubmitted(false);
        },
      },
    );
  }

  return (
    <Card aria-labelledby="sharing-record-title">
      <CardHeader
        titleId="sharing-record-title"
        title="Record what the contract says"
        description="A new record replaces the current one for every later decision. Earlier records are kept."
      />
      <form onSubmit={submit} noValidate>
        <CardBody className={s.stack}>
          <RadioCards
            legend="Does the customer's contract allow sharing anonymised patterns?"
            options={[
              {
                value: 'yes',
                label: 'Yes, it allows sharing',
                description: 'Curators may build and check batches from this customer.',
              },
              {
                value: 'no',
                label: 'No, it does not',
                description:
                  'Nothing new is shared. Batches waiting for a decision cannot be promoted.',
              },
            ]}
            value={form.allowed}
            onValueChange={(v) => set('allowed', v)}
            error={errors.allowed}
          />
          <Field
            label="Contract or clause reference"
            help="Where the contract says this, for example the agreement name and clause number."
            error={errors.reference}
            required
          >
            <Input
              value={form.reference}
              onChange={(e) => set('reference', e.target.value)}
              maxLength={200}
              autoComplete="off"
            />
          </Field>
          <Field label="Note" help="Optional." error={errors.note}>
            <Textarea
              rows={3}
              value={form.note}
              onChange={(e) => set('note', e.target.value)}
              maxLength={2000}
            />
          </Field>
          <FormError error={record.error} fields={FIELDS} />
        </CardBody>
        <CardFooter>
          <Button type="submit" variant="primary" loading={record.isPending}>
            Record contract
          </Button>
        </CardFooter>
      </form>
    </Card>
  );
}
