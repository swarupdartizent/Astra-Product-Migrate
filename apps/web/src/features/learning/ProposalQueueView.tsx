import { Inbox } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useDecideProposal, useProposalQueue, useReleaseProposal } from '@/api/learning';
import type { Proposal } from '@/api/learning-types';
import { usePacks } from '@/api/packs';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormDialog } from '@/app/FormDialog';
import { FormError } from '@/app/FormError';
import { mergeFieldErrors } from '@/lib/forms';
import {
  Button,
  Callout,
  EmptyState,
  Field,
  Input,
  SegmentedControl,
  Skeleton,
  Textarea,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import {
  noteError,
  proposalStatus,
  PROPOSAL_STATUS_FILTERS,
  type ProposalStatusFilter,
} from './model';
import { ProposalCard } from './ProposalCard';
import styles from './Learning.module.css';

type Dialog = { proposal: Proposal; action: 'accept' | 'reject' | 'release' } | null;

/**
 * The curators' queue of ontology proposals (E06.F3.S1). By design it shows no customer, project
 * or proposer: curators judge the change and its anonymised evidence alone.
 */
export function ProposalQueueView({
  status,
  onStatus,
}: {
  status: ProposalStatusFilter;
  onStatus: (status: ProposalStatusFilter) => void;
}) {
  const q = useProposalQueue(status === 'all' ? null : status);
  const [dialog, setDialog] = useState<Dialog>(null);
  return (
    <div className={s.stack}>
      <Callout tone="info" title="Who proposed it is hidden on purpose">
        The queue shows no customer, project or proposer, so each change is judged on its definition
        and anonymised evidence. Accepted changes reach projects only when released in a newer
        published version of the pack.
      </Callout>
      <SegmentedControl<ProposalStatusFilter>
        label="Show proposals"
        options={PROPOSAL_STATUS_FILTERS.map((st) => ({
          value: st,
          label: st === 'all' ? 'All' : proposalStatus(st).label,
        }))}
        value={status}
        onValueChange={onStatus}
      />
      {q.isPending ? (
        <Skeleton height="10rem" />
      ) : q.isError ? (
        <ApiErrorView
          error={q.error}
          title="Could not load the proposals"
          onRetry={() => void q.refetch()}
          retrying={q.isFetching}
        />
      ) : q.data.proposals.length === 0 ? (
        <EmptyState
          icon={<Inbox />}
          title={status === 'open' ? 'No open proposals' : 'No proposals here'}
          body={
            status === 'open'
              ? 'Projects propose changes to domain packs from their discovery evidence. New ones appear here.'
              : 'Choose another status to see other proposals.'
          }
        />
      ) : (
        <ul className={styles.plainList} aria-label="Proposals">
          {q.data.proposals.map((p) => (
            <li key={p.id}>
              <ProposalCard
                proposal={p}
                actions={
                  p.status === 'open' ? (
                    <>
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() => setDialog({ proposal: p, action: 'accept' })}
                      >
                        Accept…
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setDialog({ proposal: p, action: 'reject' })}
                      >
                        Reject…
                      </Button>
                    </>
                  ) : p.status === 'accepted' ? (
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => setDialog({ proposal: p, action: 'release' })}
                    >
                      Record the release…
                    </Button>
                  ) : null
                }
              />
            </li>
          ))}
        </ul>
      )}
      {dialog && dialog.action !== 'release' ? (
        <DecideDialog
          proposal={dialog.proposal}
          action={dialog.action}
          onClose={() => setDialog(null)}
        />
      ) : null}
      {dialog?.action === 'release' ? (
        <ReleaseDialog proposal={dialog.proposal} onClose={() => setDialog(null)} />
      ) : null}
    </div>
  );
}

function DecideDialog({
  proposal,
  action,
  onClose,
}: {
  proposal: Proposal;
  action: 'accept' | 'reject';
  onClose: () => void;
}) {
  const decide = useDecideProposal();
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
      title={action === 'accept' ? 'Accept the proposal' : 'Reject the proposal'}
      description={
        action === 'accept'
          ? `${proposal.label}. Accepting does not change the pack yet: release it in a newer version of ${proposal.pack_name}.`
          : `${proposal.label}. The project sees your note.`
      }
      submitLabel={action === 'accept' ? 'Accept' : 'Reject'}
      tone={action === 'accept' ? 'default' : 'danger'}
      pending={decide.isPending}
      error={decide.error}
      fields={['note']}
      onSubmit={() => {
        setSubmitted(true);
        if (client.note) return;
        decide.mutate(
          { id: proposal.id, body: { action, note: note.trim() } },
          {
            onSuccess: () => {
              toast.success(action === 'accept' ? 'Proposal accepted' : 'Proposal rejected');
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

function ReleaseDialog({ proposal, onClose }: { proposal: Proposal; onClose: () => void }) {
  const release = useReleaseProposal();
  const packs = usePacks({ type: 'domain', status: 'published', name: proposal.pack_name });
  const newer = useMemo(
    () =>
      (packs.data ?? [])
        .filter((p) => p.name === proposal.pack_name && p.version !== proposal.base_version)
        .map((p) => `${p.name}@${p.version}`),
    [packs.data, proposal.pack_name, proposal.base_version],
  );
  const [ref, setRef] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const trimmed = ref.trim();
  const client = {
    pack:
      trimmed.length < 5 || !trimmed.includes('@')
        ? `Name the published version, like ${proposal.pack_name}@1.2.0.`
        : undefined,
  };
  const errors = mergeFieldErrors(client, release.error, submitted);
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title="Record the release"
      description={`${proposal.label}. Name the published version of ${proposal.pack_name} that contains this change. It must be newer than ${proposal.base_version}, the version it was proposed against.`}
      submitLabel="Record release"
      pending={release.isPending}
      error={null}
      onSubmit={() => {
        setSubmitted(true);
        if (client.pack) return;
        release.mutate(
          { id: proposal.id, body: { pack: trimmed } },
          {
            onSuccess: (p) => {
              toast.success(`Released in ${p.released_in ?? trimmed}`);
              onClose();
            },
          },
        );
      }}
    >
      <Field
        label="Published pack version"
        help={
          newer.length > 0
            ? `Other published versions: ${newer.join(', ')}.`
            : `No other published version of ${proposal.pack_name} yet. Publish one in the pack library first; it needs a golden dataset test.`
        }
        error={errors.pack}
        required
      >
        <Input
          value={ref}
          onChange={(e) => {
            setRef(e.target.value);
            if (release.error) release.reset();
          }}
          placeholder={`${proposal.pack_name}@x.y.z`}
          autoComplete="off"
          spellCheck={false}
        />
      </Field>
      {/* The server's refusal (not published, not newer) sits under the version it refers to. */}
      <FormError error={release.error} fields={['pack']} />
    </FormDialog>
  );
}
