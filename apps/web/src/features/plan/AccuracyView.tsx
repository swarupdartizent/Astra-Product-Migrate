import { Link } from '@tanstack/react-router';
import { ChartColumn } from 'lucide-react';
import { useEstimateAccuracy } from '@/api/planning';
import type { EstimateAccuracy } from '@/api/planning-types';
import type { Project } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { Badge, Callout, Card, CardBody, CardHeader, EmptyState, Mono, Skeleton } from '@/ui';
import s from '../shared.module.css';
import { ACCURACY_TERMS, formatPct, humanize, trendSentence, type PlanSection } from './model';
import styles from './Plan.module.css';

/**
 * Estimate accuracy (I14, E21.F3.S2): planned against actual hours per wave, the trend from the
 * first wave to the last, and the calibration factors later estimates use. Actual effort comes
 * from the CSV import under Baselines and exports.
 */
export function AccuracyView({
  project,
  onSection,
}: {
  project: Project;
  onSection: (s: PlanSection) => void;
}) {
  const q = useEstimateAccuracy(project.id);
  if (q.isPending) return <Skeleton height="12rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load the estimate accuracy"
        onRetry={() => void q.refetch()}
        retrying={q.isFetching}
      />
    );
  }
  const a = q.data;
  const importLink = (
    <Link
      to="/projects/$projectId"
      params={{ projectId: project.id }}
      search={{ tab: 'plan', section: 'baselines' }}
      onClick={(e) => {
        // Inside the project page, switch section in place (the link stays shareable).
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
        e.preventDefault();
        onSection('baselines');
      }}
    >
      Import actual effort under Baselines and exports
    </Link>
  );
  if (a.tasks_with_actuals === 0) {
    return (
      <Card>
        <CardBody>
          <EmptyState
            icon={<ChartColumn />}
            title="No actual effort yet"
            body={
              <>
                Accuracy compares planned hours with the hours people logged. Export the tasks to
                Jira or Azure DevOps, then import the logged hours as a CSV file. {importLink}.
              </>
            }
          />
        </CardBody>
      </Card>
    );
  }
  return (
    <div className={s.stack}>
      <Callout
        tone={
          a.trend?.direction === 'improving'
            ? 'success'
            : a.trend?.direction === 'worsening'
              ? 'warning'
              : 'info'
        }
        title={
          a.trend
            ? a.trend.direction === 'improving'
              ? 'Improving'
              : a.trend.direction === 'worsening'
                ? 'Getting worse'
                : 'Unchanged'
            : 'No trend yet'
        }
      >
        {a.trend ? trendSentence(a.trend) : 'A trend needs actual effort in at least two waves.'}{' '}
        Based on {a.tasks_with_actuals.toLocaleString()} task(s) with actual effort. {importLink}.
      </Callout>
      <WavesCard accuracy={a} />
      <FactorsCard accuracy={a} />
    </div>
  );
}

function WavesCard({ accuracy: a }: { accuracy: EstimateAccuracy }) {
  const terms = [
    ...ACCURACY_TERMS.filter((t) => a.definitions[t.key]),
    ...Object.keys(a.definitions)
      .filter((k) => !ACCURACY_TERMS.some((t) => t.key === k))
      .map((k) => ({ key: k, label: humanize(k.replace(/_pct$/, '')) })),
  ];
  return (
    <Card flush aria-labelledby="acc-waves">
      <CardHeader
        titleId="acc-waves"
        title="Planned and actual hours per wave"
        description="Planned hours are what the plan showed when the task was planned. Waves are in plan order."
      />
      <div
        className={styles.accWrap}
        // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
        role="region"
        aria-label="Estimate accuracy per wave"
      >
        <table className={styles.accTable}>
          <caption className="sr-only">
            Planned and actual hours, error, mean absolute error, share within range, and calibrated
            and overridden tasks per wave
          </caption>
          <thead>
            <tr>
              <th scope="col">Wave</th>
              <th scope="col" className={styles.accNum}>
                Tasks
              </th>
              <th scope="col" className={styles.accNum}>
                Planned hours
              </th>
              <th scope="col" className={styles.accNum}>
                Actual hours
              </th>
              <th scope="col" className={styles.accNum}>
                Error
              </th>
              <th scope="col" className={styles.accNum}>
                Mean absolute error per task
              </th>
              <th scope="col" className={styles.accNum}>
                Within range
              </th>
              <th scope="col" className={styles.accNum}>
                Calibrated tasks
              </th>
              <th scope="col" className={styles.accNum}>
                Overridden tasks
              </th>
            </tr>
          </thead>
          <tbody>
            {a.waves.map((w) => (
              <tr key={w.wave ?? '(none)'}>
                <th scope="row">{w.name}</th>
                <td className={styles.accNum}>{w.tasks.toLocaleString()}</td>
                <td className={styles.accNum}>{w.planned_hours.toLocaleString()}</td>
                <td className={styles.accNum}>{w.actual_hours.toLocaleString()}</td>
                <td className={styles.accNum}>{formatPct(w.error_pct, true)}</td>
                <td className={styles.accNum}>{formatPct(w.mean_abs_error_pct)}</td>
                <td className={styles.accNum}>{formatPct(w.within_range_pct)}</td>
                <td className={styles.accNum}>{w.calibrated_tasks.toLocaleString()}</td>
                <td className={styles.accNum}>{w.overridden_tasks.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <CardBody>
        <dl className={styles.terms}>
          {terms.map((t) => (
            <div key={t.key}>
              <dt>{t.label}</dt>
              <dd>{a.definitions[t.key]}</dd>
            </div>
          ))}
          <div>
            <dt>Calibrated tasks</dt>
            <dd>Tasks planned with a calibration factor learnt from earlier actual effort.</dd>
          </div>
          <div>
            <dt>Overridden tasks</dt>
            <dd>Tasks whose hours a person changed. They do not calibrate later estimates.</dd>
          </div>
        </dl>
      </CardBody>
    </Card>
  );
}

function FactorsCard({ accuracy: a }: { accuracy: EstimateAccuracy }) {
  const rules = Object.entries(a.factors).sort(([x], [y]) => x.localeCompare(y));
  return (
    <Card flush aria-labelledby="acc-factors">
      <CardHeader
        titleId="acc-factors"
        title="Calibration factors"
        description={`What later estimates of each estimation rule are multiplied by: the median of actual ÷ uncalibrated estimate over past tasks. A rule is calibrated once it has ${String(a.min_samples)} past tasks; overridden tasks are left out.`}
      />
      {rules.length === 0 ? (
        <CardBody>
          <EmptyState
            compact
            title="No rule has actual effort yet"
            body="Imported tasks that came from an estimation rule calibrate that rule."
          />
        </CardBody>
      ) : (
        <div
          className={styles.accWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label="Calibration factors per rule"
        >
          <table className={styles.accTable}>
            <caption className="sr-only">
              Calibration factor, past tasks and status per estimation rule
            </caption>
            <thead>
              <tr>
                <th scope="col">Rule</th>
                <th scope="col" className={styles.accNum}>
                  Factor
                </th>
                <th scope="col" className={styles.accNum}>
                  Past tasks
                </th>
                <th scope="col">Status</th>
                <th scope="col">Note</th>
              </tr>
            </thead>
            <tbody>
              {rules.map(([rule, f]) => {
                const calibrated = f.samples >= a.min_samples;
                return (
                  <tr key={rule}>
                    <th scope="row">
                      <Mono>{rule}</Mono>
                    </th>
                    <td className={styles.accNum}>× {f.factor.toLocaleString()}</td>
                    <td className={styles.accNum}>{f.samples.toLocaleString()}</td>
                    <td>
                      {calibrated ? (
                        <Badge tone="success">Calibrated</Badge>
                      ) : (
                        <Badge tone="warning">Not calibrated</Badge>
                      )}
                    </td>
                    <td>
                      <span className={s.cellStack}>
                        <span>{f.note}</span>
                        {f.past_tasks.length > 0 ? (
                          <span className={`${s.xs} ${s.muted}`}>
                            Past tasks: {f.past_tasks.join(', ')}
                            {f.samples > f.past_tasks.length ? ', …' : ''}
                          </span>
                        ) : null}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
