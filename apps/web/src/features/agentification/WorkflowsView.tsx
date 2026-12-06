import { Workflow as WorkflowIcon } from 'lucide-react';
import { useWorkflows } from '@/api/agentification';
import type { Workflow } from '@/api/agentification-types';
import type { Project } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { Badge, Card, CardBody, CardHeader, EmptyState, KeyValueList, Skeleton } from '@/ui';
import s from '../shared.module.css';
import { hours, minutes, num, pct } from './model';
import styles from './Agentification.module.css';

/**
 * Workflows (E08.F2.S4): each workflow rebuilt from the imported process logs, with its steps,
 * volumes and times, the most common paths and the hand-offs between steps. Work time without
 * start events is shown as not measured, never as zero.
 */
export function WorkflowsView({ project }: { project: Project }) {
  const q = useWorkflows(project.id);
  if (q.isPending) return <Skeleton height="16rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load the workflows"
        onRetry={() => void q.refetch()}
        retrying={q.isFetching}
      />
    );
  }
  const { workflows, imports } = q.data;
  return (
    <div className={s.stack}>
      <p className={`${s.small} ${s.muted}`} style={{ maxWidth: '48rem' }}>
        Rebuilt from {imports.length.toLocaleString()} process-log{' '}
        {imports.length === 1 ? 'import' : 'imports'} on this project&apos;s source connections.
        Import more on the tenant&apos;s source connections page.
      </p>
      {workflows.length === 0 ? (
        <EmptyState
          icon={<WorkflowIcon />}
          title="No workflows yet"
          body="Import a process log (workflow history, task or ticket events) on a source connection of this project. Its workflows appear here."
        />
      ) : (
        workflows.map((w) => <WorkflowCard key={w.process} workflow={w} />)
      )}
    </div>
  );
}

function slug(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, '-');
}

function WorkflowCard({ workflow: w }: { workflow: Workflow }) {
  const id = `wf-${slug(w.process)}`;
  const outcomes = Object.entries(w.outcomes);
  return (
    <Card aria-labelledby={id}>
      <CardHeader
        titleId={id}
        title={w.process}
        description={`${w.cases.toLocaleString()} cases and ${w.events.toLocaleString()} events over ${String(w.days)} day${w.days === 1 ? '' : 's'}`}
        actions={w.work_measured ? null : <Badge tone="warning">Work time not measured</Badge>}
      />
      <CardBody className={s.stack}>
        <KeyValueList
          items={[
            { key: 'cpm', label: 'Cases a month', value: num(w.cases_per_month) },
            { key: 'duration', label: 'Case duration', value: hours(w.case_hours) },
            {
              key: 'work',
              label: 'Human work per case',
              value: minutes(w.human_work_minutes_per_case),
            },
            {
              key: 'human',
              label: 'Done by people',
              value: w.human_share === null ? 'Not recorded' : pct(w.human_share),
            },
            { key: 'rework', label: 'Cases with rework', value: pct(w.rework_rate) },
            {
              key: 'paths',
              label: 'Paths',
              value: `${w.variant_count.toLocaleString()} in all; the 3 most common cover ${pct(w.top3_share)} of cases`,
            },
            {
              key: 'data',
              label: 'Data fields filled',
              value:
                w.data_completeness === null
                  ? 'No data fields in the log'
                  : `${pct(w.data_completeness)} of ${String(w.data_fields.length)} fields`,
            },
            {
              key: 'outcomes',
              label: 'Outcomes',
              value:
                outcomes.length === 0
                  ? 'None recorded'
                  : outcomes.map(([o, n]) => `${o}: ${n.toLocaleString()}`).join(' · '),
            },
          ]}
        />
        {!w.work_measured ? (
          <p className={s.small}>
            The log has no start events, so work time is not measured. Wait times are measured
            between steps.
          </p>
        ) : null}
        <StepsTable workflow={w} />
        <PathsTable workflow={w} />
        <HandoffsTable workflow={w} />
      </CardBody>
    </Card>
  );
}

function StepsTable({ workflow: w }: { workflow: Workflow }) {
  const label = `Steps of ${w.process}`;
  return (
    <section aria-label={label} className={s.stackSm}>
      <h3 className={styles.subheading}>Steps</h3>
      <div
        className={styles.tableWrap}
        // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
        role="region"
        aria-label={`${label}, table`}
      >
        <table className={styles.table}>
          <caption className="sr-only">
            {label}, most executed first: executions, cases, work and wait time (median and 90th
            percentile), share done by people and rework
          </caption>
          <thead>
            <tr>
              <th scope="col">Step</th>
              <th scope="col" className={styles.num}>
                Executions
              </th>
              <th scope="col" className={styles.num}>
                Cases
              </th>
              <th scope="col">Work time</th>
              <th scope="col">Wait time</th>
              <th scope="col" className={styles.num}>
                Done by people
              </th>
              <th scope="col" className={styles.num}>
                Rework cases
              </th>
            </tr>
          </thead>
          <tbody>
            {w.steps.map((st) => (
              <tr key={st.activity}>
                <th scope="row">{st.activity}</th>
                <td className={styles.num}>{st.executions.toLocaleString()}</td>
                <td className={styles.num}>{st.cases.toLocaleString()}</td>
                <td>{minutes(st.work_minutes)}</td>
                <td>{minutes(st.wait_minutes)}</td>
                <td className={styles.num}>
                  {st.human_share === null ? 'Not recorded' : pct(st.human_share)}
                </td>
                <td className={styles.num}>{st.rework_cases.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function PathsTable({ workflow: w }: { workflow: Workflow }) {
  const label = `Most common paths of ${w.process}`;
  return (
    <section aria-label={label} className={s.stackSm}>
      <h3 className={styles.subheading}>Most common paths</h3>
      {w.variants.length === 0 ? (
        <p className={s.small}>No completed steps.</p>
      ) : (
        <ol className={styles.plainList}>
          {w.variants.map((v) => (
            <li key={v.steps.join('→')} className={s.stackSm}>
              <span className={s.small}>
                <strong>{pct(v.share, 1)} of cases</strong> ({v.cases.toLocaleString()}), duration{' '}
                {hours(v.case_hours)}
              </span>
              <span className={`${styles.path} ${s.small}`}>{v.steps.join(' → ')}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function HandoffsTable({ workflow: w }: { workflow: Workflow }) {
  const label = `Hand-offs of ${w.process}`;
  return (
    <section aria-label={label} className={s.stackSm}>
      <h3 className={styles.subheading}>Hand-offs between steps</h3>
      {w.handoffs.length === 0 ? (
        <p className={s.small}>None.</p>
      ) : (
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label={`${label}, table`}
        >
          <table className={styles.table}>
            <caption className="sr-only">{label}: from, to and cases, most common first</caption>
            <thead>
              <tr>
                <th scope="col">From</th>
                <th scope="col">To</th>
                <th scope="col" className={styles.num}>
                  Cases
                </th>
              </tr>
            </thead>
            <tbody>
              {w.handoffs.map((h) => (
                <tr key={`${h.from}→${h.to}`}>
                  <td>{h.from}</td>
                  <td>{h.to}</td>
                  <td className={styles.num}>{h.cases.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
