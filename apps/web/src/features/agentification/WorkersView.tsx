import { Link } from '@tanstack/react-router';
import { Bot } from 'lucide-react';
import { useWorkers } from '@/api/agentification';
import type { Project } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { Badge, EmptyState, Skeleton, StatusPill, Timestamp } from '@/ui';
import s from '../shared.module.css';
import { workerStatus } from './model';
import styles from './Agentification.module.css';

/** The project's Digital Workers: status, owner, autonomy level and open alerts. */
export function WorkersView({ project }: { project: Project }) {
  const q = useWorkers(project.id);
  if (q.isPending) return <Skeleton height="10rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load the Digital Workers"
        onRetry={() => void q.refetch()}
        retrying={q.isFetching}
      />
    );
  }
  if (q.data.length === 0) {
    return (
      <EmptyState
        icon={<Bot />}
        title="No Digital Workers yet"
        body="Create one from a candidate. A worker is designed, certified in the test range, then released."
      />
    );
  }
  return (
    <div
      className={styles.tableWrap}
      // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      role="region"
      aria-label="Digital Workers"
    >
      <table className={styles.table}>
        <caption className="sr-only">
          Digital Workers of this project: workflow, status, owner, autonomy level and open alerts
        </caption>
        <thead>
          <tr>
            <th scope="col">Worker</th>
            <th scope="col">Workflow</th>
            <th scope="col">Status</th>
            <th scope="col">Owner</th>
            <th scope="col" className={styles.num}>
              Autonomy level
            </th>
            <th scope="col" className={styles.num}>
              Open alerts
            </th>
            <th scope="col">Created</th>
          </tr>
        </thead>
        <tbody>
          {q.data.map((w) => {
            const st = workerStatus(w.status);
            return (
              <tr key={w.id}>
                <th scope="row">
                  <Link
                    to="/digital-workers/$workerId"
                    params={{ workerId: w.id }}
                    className={s.cellLink}
                  >
                    {w.name}
                  </Link>
                </th>
                <td>{w.process}</td>
                <td>
                  <StatusPill tone={st.tone}>{st.label}</StatusPill>
                </td>
                <td>{w.owner.name ?? '—'}</td>
                <td className={styles.num}>{w.autonomy_level ?? 'Not released'}</td>
                <td className={styles.num}>
                  {w.open_alerts > 0 ? <Badge tone="danger">{w.open_alerts} open</Badge> : 'None'}
                </td>
                <td>
                  <Timestamp value={w.created_at} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
