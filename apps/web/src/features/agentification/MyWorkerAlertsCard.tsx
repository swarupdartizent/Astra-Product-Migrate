import { Link } from '@tanstack/react-router';
import { useMyWorkerAlerts } from '@/api/agentification';
import { ApiErrorView } from '@/app/ApiErrorView';
import { Card, CardBody, CardHeader, Timestamp } from '@/ui';
import s from '../shared.module.css';
import { alertKind } from './model';
import styles from './Agentification.module.css';

/**
 * Open alerts of the Digital Workers the signed-in person owns. Shown on Home only when there
 * are some (or when they could not be loaded), each linking to the worker's production view.
 */
export function MyWorkerAlertsCard() {
  const q = useMyWorkerAlerts();
  if (q.isPending) return null;
  if (q.isError) {
    return (
      <Card aria-labelledby="my-worker-alerts">
        <CardHeader titleId="my-worker-alerts" title="Your Digital Worker alerts" />
        <CardBody>
          <ApiErrorView
            error={q.error}
            title="Could not load your Digital Worker alerts"
            onRetry={() => void q.refetch()}
            retrying={q.isFetching}
            compact
            headingLevel={3}
          />
        </CardBody>
      </Card>
    );
  }
  if (q.data.length === 0) return null;
  return (
    <Card aria-labelledby="my-worker-alerts">
      <CardHeader
        titleId="my-worker-alerts"
        title={`Your Digital Worker alerts (${String(q.data.length)} open)`}
        description="You are the named owner of these workers. Open a worker to acknowledge an alert or roll it back."
      />
      <CardBody>
        <ul className={styles.plainList}>
          {q.data.map((a) => (
            <li key={a.id} className={s.cellStack}>
              <Link
                to="/digital-workers/$workerId"
                params={{ workerId: a.worker_id }}
                search={{ tab: 'production' }}
                className={s.cellLink}
              >
                {a.worker ?? 'Digital Worker'}: {alertKind(a.kind)}
              </Link>
              <span className={s.small}>{a.message}</span>
              <span className={`${s.xs} ${s.muted}`}>
                <Timestamp value={a.created_at} />
              </span>
            </li>
          ))}
        </ul>
      </CardBody>
    </Card>
  );
}
