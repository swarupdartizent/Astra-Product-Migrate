import { Database } from 'lucide-react';
import { useSharedMemory } from '@/api/learning';
import { ApiErrorView } from '@/app/ApiErrorView';
import { EmptyState, Field, Select, Skeleton, Timestamp } from '@/ui';
import s from '../shared.module.css';
import { humanize } from './model';
import styles from './Learning.module.css';

const ALL = '__all__';

/**
 * Shared memory (E21.F1.S2): promoted patterns across customers, read only. No tenant appears:
 * a pattern cannot be traced back to the customer it came from.
 */
export function SharedMemoryView({
  subject,
  onSubject,
}: {
  subject: string | null;
  onSubject: (subject: string | null) => void;
}) {
  // The unfiltered list supplies the subject types to filter by (the API has no list of them).
  const all = useSharedMemory(null);
  const q = useSharedMemory(subject);
  const subjects = [...new Set((all.data?.patterns ?? []).map((p) => p.subject_type))].sort();
  if (subject && !subjects.includes(subject)) subjects.unshift(subject);
  return (
    <div className={s.stack}>
      <p className={`${s.small} ${s.muted}`} style={{ maxWidth: '48rem' }}>
        Patterns promoted from checked batches. They carry no customer: the customer, its projects
        and connections were removed before the sample was checked.
      </p>
      <div style={{ maxWidth: '20rem' }}>
        <Field label="Subject type">
          <Select
            options={[
              { value: ALL, label: 'All subject types' },
              ...subjects.map((st) => ({ value: st, label: humanize(st) })),
            ]}
            value={subject ?? ALL}
            onValueChange={(v) => onSubject(v === ALL ? null : v)}
          />
        </Field>
      </div>
      {q.isPending ? (
        <Skeleton height="10rem" />
      ) : q.isError ? (
        <ApiErrorView
          error={q.error}
          title="Could not load shared memory"
          onRetry={() => void q.refetch()}
          retrying={q.isFetching}
        />
      ) : q.data.patterns.length === 0 ? (
        <EmptyState
          icon={<Database />}
          title={subject ? 'No shared patterns of this subject type' : 'Nothing shared yet'}
          body="Patterns appear here when a curator promotes a checked batch."
        />
      ) : (
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label="Shared patterns"
        >
          <table className={styles.table}>
            <caption className="sr-only">
              Shared patterns, newest first: subject type, kind, evidence pattern, the option people
              chose, the options and how many decisions are behind it. No customer is shown.
            </caption>
            <thead>
              <tr>
                <th scope="col">Subject type</th>
                <th scope="col">Kind</th>
                <th scope="col">Evidence pattern</th>
                <th scope="col">Chosen</th>
                <th scope="col">Options</th>
                <th scope="col" className={styles.num}>
                  Decisions
                </th>
                <th scope="col">Shared</th>
              </tr>
            </thead>
            <tbody>
              {q.data.patterns.map((p) => (
                <tr key={p.id}>
                  <th scope="row">{humanize(p.subject_type)}</th>
                  <td>{humanize(p.kind)}</td>
                  <td>{p.pattern_key}</td>
                  <td>{p.chosen}</td>
                  <td>{p.options.join(' · ')}</td>
                  <td className={styles.num}>{p.decisions.toLocaleString()}</td>
                  <td>
                    <Timestamp value={p.created_at} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
