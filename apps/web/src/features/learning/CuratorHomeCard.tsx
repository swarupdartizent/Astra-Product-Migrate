import { Link } from '@tanstack/react-router';
import type { ReactNode } from 'react';
import { useMemoryBatchesOf, useProposalQueue } from '@/api/learning';
import { useTenants } from '@/api/tenancy';
import { usePermissions } from '@/app/permissions';
import { Card, CardBody, CardHeader, Skeleton } from '@/ui';
import s from '../shared.module.css';
import styles from './Learning.module.css';

/**
 * For ontology and pack curators on Home: open ontology proposals and shared-memory batches
 * waiting for their sample to be checked. Shown only to people who curate.
 */
export function CuratorHomeCard() {
  const { can, isLoading } = usePermissions();
  const proposals = can('ontology:curate');
  const memory = can('memory:curate');
  if (isLoading || (!proposals && !memory)) return null;
  return (
    <Card aria-labelledby="curator-title">
      <CardHeader
        titleId="curator-title"
        title="Curation"
        description="Work waiting for a curator."
      />
      <CardBody>
        <dl className={styles.figures}>
          {proposals ? <OpenProposals /> : null}
          {memory ? <BatchesInSampling /> : null}
        </dl>
      </CardBody>
    </Card>
  );
}

function Figure({ label, value, link }: { label: string; value: ReactNode; link: ReactNode }) {
  return (
    <div className={styles.figure}>
      <dt>{label}</dt>
      <dd>{value}</dd>
      <dd className={styles.figureLink}>{link}</dd>
    </div>
  );
}

function OpenProposals() {
  const q = useProposalQueue('open');
  return (
    <Figure
      label="Open ontology proposals"
      value={
        q.isPending ? (
          <Skeleton width="2rem" />
        ) : q.isError ? (
          <span className={s.small}>Could not be counted</span>
        ) : (
          q.data.proposals.length
        )
      }
      link={
        <Link
          to="/curation"
          search={{ section: 'proposals', status: 'open' }}
          className={s.cellLink}
        >
          Review proposals
        </Link>
      }
    />
  );
}

function BatchesInSampling() {
  const tenants = useTenants();
  const ids = (tenants.data ?? []).filter((t) => t.status !== 'deleted').map((t) => t.id);
  const lists = useMemoryBatchesOf(ids, tenants.isSuccess);
  const pending = tenants.isPending || lists.some((l) => l.isPending);
  const failed = tenants.isError || lists.some((l) => l.isError);
  const count = lists.reduce(
    (n, l) => n + (l.data?.batches.filter((b) => b.status === 'sampling').length ?? 0),
    0,
  );
  return (
    <Figure
      label="Batches waiting for their sample to be checked"
      value={
        pending ? (
          <Skeleton width="2rem" />
        ) : failed ? (
          <span className={s.small}>Could not be counted</span>
        ) : (
          count
        )
      }
      link={
        <Link to="/curation" search={{ section: 'batches' }} className={s.cellLink}>
          Check batches
        </Link>
      }
    />
  );
}
