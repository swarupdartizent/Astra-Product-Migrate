import { Network, Plus, X } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useDiscoveryRuns, useGraph } from '@/api/discovery';
import { useProjectProposals, usePropose } from '@/api/learning';
import type { Proposal, ProposalKind } from '@/api/learning-types';
import { usePacks } from '@/api/packs';
import type { Project } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormDialog } from '@/app/FormDialog';
import { FormError } from '@/app/FormError';
import { hasErrors, mergeFieldErrors } from '@/lib/forms';
import { useDebouncedValue } from '@/lib/useDebouncedValue';
import {
  Button,
  Callout,
  CheckboxGroup,
  EmptyState,
  Field,
  IconButton,
  Input,
  RadioCards,
  Select,
  Skeleton,
  Spinner,
  Textarea,
  Timestamp,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import {
  MAX_EVIDENCE,
  PROPOSAL_KINDS,
  proposalErrors,
  type ProposalField,
  type ProposalForm,
} from './model';
import { ProposalCard } from './ProposalCard';
import styles from './Learning.module.css';

/**
 * Ontology proposals of a project (E06.F3.S1): a change to a published domain pack, proposed with
 * anonymised evidence from the project's latest finished discovery.
 */
export function ProposalsView({ project }: { project: Project }) {
  const q = useProjectProposals(project.id);
  const canPropose = project.permissions.includes('source:manage');
  const [proposing, setProposing] = useState(false);
  return (
    <div className={s.stack}>
      <div className={s.row} style={{ justifyContent: 'space-between' }}>
        <p className={`${s.small} ${s.muted}`} style={{ maxWidth: '48rem' }}>
          Propose a change to a published domain pack. Curators decide without seeing which customer
          or project proposed it, and an accepted change reaches projects in a newer version of the
          pack.
        </p>
        {canPropose ? (
          <Button
            variant="primary"
            leadingIcon={<Plus aria-hidden="true" />}
            onClick={() => setProposing(true)}
          >
            Propose a change
          </Button>
        ) : null}
      </div>
      {q.isPending ? (
        <Skeleton height="10rem" />
      ) : q.isError ? (
        <ApiErrorView
          error={q.error}
          title="Could not load the project's proposals"
          onRetry={() => void q.refetch()}
          retrying={q.isFetching}
        />
      ) : q.data.proposals.length === 0 ? (
        <EmptyState
          icon={<Network />}
          title="No proposals yet"
          body={
            canPropose
              ? 'When discovery shows a business concept the domain pack lacks or describes poorly, propose a change.'
              : 'People who manage this tenant’s sources propose changes to domain packs from discovery evidence.'
          }
        />
      ) : (
        <ul className={styles.plainList} aria-label="Proposals of this project">
          {q.data.proposals.map((p: Proposal) => (
            <li key={p.id}>
              <ProposalCard proposal={p} />
            </li>
          ))}
        </ul>
      )}
      {proposing ? <ProposeDialog project={project} onClose={() => setProposing(false)} /> : null}
    </div>
  );
}

const EMPTY: ProposalForm = {
  pack: '',
  kind: '',
  concept: '',
  label: '',
  definition: '',
  nodeIds: [],
};

const FIELDS: readonly ProposalField[] = [
  'pack',
  'kind',
  'concept',
  'label',
  'definition',
  'node_ids',
];

function ProposeDialog({ project, onClose }: { project: Project; onClose: () => void }) {
  const propose = usePropose(project.id);
  const packs = usePacks({ type: 'domain', status: 'published' });
  const [form, setForm] = useState<ProposalForm>(EMPTY);
  const [names, setNames] = useState<Record<string, string>>({});
  const [submitted, setSubmitted] = useState(false);
  const client = proposalErrors(form);
  const errors = mergeFieldErrors(client, propose.error, submitted);
  const packNames = useMemo(
    () => [...new Set((packs.data ?? []).map((p) => p.name))].sort(),
    [packs.data],
  );

  function set<K extends keyof ProposalForm>(key: K, value: ProposalForm[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
    if (propose.error) propose.reset();
  }

  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title="Propose a change to a domain pack"
      description="Against the latest published version of the pack. Do not name the customer, the project, a connection or an element: such text is refused."
      submitLabel="Send proposal"
      size="lg"
      pending={propose.isPending}
      error={null}
      onSubmit={() => {
        setSubmitted(true);
        if (hasErrors(client) || !form.kind) return;
        propose.mutate(
          {
            pack: form.pack,
            kind: form.kind,
            concept: form.kind === 'new_concept' ? null : form.concept.trim(),
            label: form.label.trim(),
            definition: form.definition.trim(),
            node_ids: form.nodeIds,
          },
          {
            onSuccess: (p) => {
              toast.success('Proposal sent to the curators', {
                description: `${p.label}, against ${p.pack_name}@${p.base_version}.`,
              });
              onClose();
            },
          },
        );
      }}
    >
      <Field
        label="Domain pack"
        error={errors.pack ?? (packs.isError ? 'The domain packs could not be listed.' : undefined)}
        required
      >
        <Select
          options={packNames.map((n) => ({ value: n, label: n }))}
          value={form.pack}
          onValueChange={(v) => set('pack', v)}
          placeholder={
            packs.isPending
              ? 'Loading…'
              : packNames.length === 0
                ? 'No domain pack is published yet'
                : 'Choose a domain pack'
          }
          disabled={packNames.length === 0}
        />
      </Field>
      <RadioCards<ProposalKind>
        legend="Kind of change"
        options={PROPOSAL_KINDS.map((k) => ({
          value: k.value,
          label: k.label,
          description: k.help,
        }))}
        value={form.kind}
        onValueChange={(v) => set('kind', v)}
        error={errors.kind}
      />
      {form.kind && form.kind !== 'new_concept' ? (
        <Field
          label="Existing concept"
          help="The concept in the pack this changes, as the pack names it."
          error={errors.concept}
          required
        >
          <Input
            value={form.concept}
            onChange={(e) => set('concept', e.target.value)}
            maxLength={200}
            autoComplete="off"
          />
        </Field>
      ) : null}
      <Field label="Label" error={errors.label} required help="2 to 200 characters.">
        <Input
          value={form.label}
          onChange={(e) => set('label', e.target.value)}
          maxLength={200}
          autoComplete="off"
        />
      </Field>
      <Field
        label="Definition"
        help="At least 20 characters, in business terms that hold for any customer."
        error={errors.definition}
        required
      >
        <Textarea
          rows={4}
          value={form.definition}
          onChange={(e) => set('definition', e.target.value)}
          maxLength={4000}
        />
      </Field>
      {/* The server's refusal (for example, text that names the customer) sits under the text. */}
      <FormError error={propose.error} fields={FIELDS} />
      <EvidencePicker
        project={project}
        value={form.nodeIds}
        names={names}
        error={errors.node_ids}
        onChange={(ids, more) => {
          set('nodeIds', ids);
          if (more) setNames((prev) => ({ ...prev, ...more }));
        }}
      />
    </FormDialog>
  );
}

/** Elements of the project's latest finished discovery, found by name, chosen as evidence. */
function EvidencePicker(props: {
  project: Project;
  value: string[];
  names: Record<string, string>;
  error: string | undefined;
  onChange: (ids: string[], names?: Record<string, string>) => void;
}) {
  const runs = useDiscoveryRuns(props.project.id);
  if (runs.isPending) return <Skeleton height="6rem" />;
  if (runs.isError) {
    return (
      <ApiErrorView
        error={runs.error}
        title="Could not load the project's discovery runs"
        onRetry={() => void runs.refetch()}
        compact
        headingLevel={3}
      />
    );
  }
  // The API takes evidence from the latest succeeded run; runs come newest first.
  const run = runs.data.find((r) => r.status === 'succeeded');
  if (!run) {
    return (
      <Callout tone="warning" title="No finished discovery yet">
        A proposal needs elements from the project&apos;s latest finished discovery as evidence. Run
        discovery on the Discovery tab first.
      </Callout>
    );
  }
  return <EvidenceSearch runId={run.id} runAt={run.created_at} {...props} />;
}

function EvidenceSearch({
  runId,
  runAt,
  value,
  names,
  error,
  onChange,
}: {
  runId: string;
  runAt: string;
  value: string[];
  names: Record<string, string>;
  error: string | undefined;
  onChange: (ids: string[], names?: Record<string, string>) => void;
}) {
  const [term, setTerm] = useState('');
  const q = useDebouncedValue(term.trim(), 300);
  const graph = useGraph(runId, { ...(q ? { q } : {}), offset: 0, limit: 25 });
  const nodes = graph.data?.nodes ?? [];
  return (
    <div className={s.stackSm}>
      <Field
        label="Find elements in the latest discovery"
        help={`Evidence keeps only each element's kind, stream, size, column types and usage, never its name. Choose 1 to ${String(MAX_EVIDENCE)}.`}
      >
        <Input
          type="search"
          value={term}
          onChange={(e) => setTerm(e.target.value)}
          placeholder="Name of a table, column or other element"
          autoComplete="off"
        />
      </Field>
      {graph.isError ? (
        <ApiErrorView
          error={graph.error}
          title="Could not search the discovery"
          onRetry={() => void graph.refetch()}
          compact
          headingLevel={3}
        />
      ) : graph.isPending ? (
        <Skeleton height="6rem" />
      ) : (
        <CheckboxGroup
          legend={
            <span className={s.row}>
              Evidence elements
              {graph.isFetching ? <Spinner size={12} label="Searching" /> : null}
            </span>
          }
          options={nodes.map((n) => ({
            value: n.id,
            label: n.element,
            description: `${n.kind} · ${n.stream}`,
            disabled: !value.includes(n.id) && value.length >= MAX_EVIDENCE,
          }))}
          value={value}
          onValueChange={(ids) =>
            onChange(ids, Object.fromEntries(nodes.map((n) => [n.id, n.element])))
          }
          maxHeight="14rem"
          emptyText={q ? `No element matches "${q}".` : 'No elements in this discovery.'}
          error={error}
        />
      )}
      {value.length > 0 ? (
        <div className={s.stackSm}>
          <p className={s.small} id="chosen-evidence">
            Chosen as evidence ({value.length} of at most {MAX_EVIDENCE}):
          </p>
          <ul className={styles.chips} aria-labelledby="chosen-evidence">
            {value.map((id) => (
              <li key={id} className={styles.chip}>
                {names[id] ?? id}
                <IconButton
                  label={`Remove ${names[id] ?? id}`}
                  size="sm"
                  icon={<X aria-hidden="true" />}
                  onClick={() => onChange(value.filter((v) => v !== id))}
                />
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <p className={`${s.xs} ${s.muted}`}>
        From the discovery run started <Timestamp value={runAt} format="absolute" />.
      </p>
    </div>
  );
}
