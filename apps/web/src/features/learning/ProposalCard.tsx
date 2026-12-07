import type { ReactNode } from 'react';
import type { Proposal } from '@/api/learning-types';
import { Badge, Mono, StatusPill, Timestamp } from '@/ui';
import s from '../shared.module.css';
import { evidenceText, proposalKind, proposalStatus } from './model';
import styles from './Learning.module.css';

/** One ontology proposal: what it changes, its anonymised evidence and where it stands. */
export function ProposalCard({
  proposal: p,
  actions,
}: {
  proposal: Proposal;
  actions?: ReactNode;
}) {
  const st = proposalStatus(p.status);
  const id = `proposal-${p.id}`;
  return (
    <article className={styles.item} aria-labelledby={id}>
      <div className={styles.itemHead}>
        <h3 id={id} className={styles.itemTitle}>
          {p.label}
        </h3>
        <span className={s.badges}>
          <StatusPill tone={st.tone}>{st.label}</StatusPill>
          <Badge>{proposalKind(p.kind)}</Badge>
        </span>
      </div>
      <dl className={styles.facts}>
        <dt>Domain pack</dt>
        <dd>
          <Mono>
            {p.pack_name}@{p.base_version}
          </Mono>
        </dd>
        {p.concept ? (
          <>
            <dt>Existing concept</dt>
            <dd>{p.concept}</dd>
          </>
        ) : null}
        <dt>Definition</dt>
        <dd>{p.definition}</dd>
        {p.released_in ? (
          <>
            <dt>Released in</dt>
            <dd>
              <Mono>{p.released_in}</Mono>
            </dd>
          </>
        ) : null}
        {p.decision_note ? (
          <>
            <dt>Curator&apos;s note</dt>
            <dd>{p.decision_note}</dd>
          </>
        ) : null}
      </dl>
      <details className={styles.details}>
        <summary className={styles.summary}>
          Evidence: {p.evidence.length} element{p.evidence.length === 1 ? '' : 's'} (anonymised)
        </summary>
        <ul className={styles.list}>
          {p.evidence.map((e, i) => (
            <li key={i}>{evidenceText(e)}</li>
          ))}
        </ul>
      </details>
      <p className={`${s.xs} ${s.muted}`}>
        Proposed <Timestamp value={p.created_at} />
        {p.decided_at ? (
          <>
            {' '}
            · decided <Timestamp value={p.decided_at} />
          </>
        ) : null}
      </p>
      {actions ? <div className={s.row}>{actions}</div> : null}
    </article>
  );
}
