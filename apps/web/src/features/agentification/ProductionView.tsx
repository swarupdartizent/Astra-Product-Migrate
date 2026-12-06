import { Rocket, Undo2 } from 'lucide-react';
import { useState } from 'react';
import {
  useAcknowledgeAlert,
  useMonitor,
  useReleaseWorker,
  useRollbackWorker,
} from '@/api/agentification';
import type { Monitor, WorkerAlert, WorkerDetail } from '@/api/agentification-types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormDialog } from '@/app/FormDialog';
import { FormError } from '@/app/FormError';
import { hasErrors, mergeFieldErrors } from '@/lib/forms';
import {
  Badge,
  Button,
  Callout,
  Card,
  CardBody,
  CardHeader,
  CopyButton,
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  Field,
  Mono,
  Select,
  Skeleton,
  StatusPill,
  Textarea,
  Timestamp,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import {
  alertKind,
  changeLabel,
  levelErrors,
  levelLabel,
  num,
  pct,
  releaseLevels,
  rollbackLevels,
} from './model';
import styles from './Agentification.module.css';

export interface ProductionViewProps {
  worker: WorkerDetail;
  permissions: readonly string[];
}

/**
 * Production (E20.F2.S3): release at a certified level, roll back, and monitor what the worker
 * reports against its outcome contract. The worker reads its level from the platform, so a
 * rollback takes effect at its next read.
 */
export function ProductionView({ worker: w, permissions }: ProductionViewProps) {
  const canOperate = permissions.includes('worker:operate');
  const monitor = useMonitor(w.id, w.status === 'in_production' ? w.poll_seconds : null);
  return (
    <div className={s.stack}>
      {monitor.data?.control_stale ? (
        <Callout tone="danger" title="The worker is not reading its level">
          It has not read its autonomy level for more than three polling intervals (
          {String(monitor.data.poll_seconds * 3)} seconds). A rollback cannot reach it until it
          reads again.
          {monitor.data.confirmed_at ? (
            <>
              {' '}
              Last read <Timestamp value={monitor.data.confirmed_at} />.
            </>
          ) : (
            ' It has never read it.'
          )}
        </Callout>
      ) : null}
      {w.release_blocked ? (
        <Callout tone="warning" title="Release is blocked">
          {w.release_blocked} Earn one in the test range.
        </Callout>
      ) : null}
      <ControlCard worker={w} canOperate={canOperate} />
      {monitor.isPending ? (
        <Skeleton height="12rem" />
      ) : monitor.isError ? (
        <ApiErrorView
          error={monitor.error}
          title="Could not load what the worker reports"
          onRetry={() => void monitor.refetch()}
          retrying={monitor.isFetching}
        />
      ) : (
        <>
          <WindowCard monitor={monitor.data} />
          <AlertsCard worker={w} alerts={monitor.data.alerts} canOperate={canOperate} />
        </>
      )}
      <HistoryCard worker={w} />
    </div>
  );
}

// ---------------------------------------------------------------- control

function ControlCard({ worker: w, canOperate }: { worker: WorkerDetail; canOperate: boolean }) {
  const [dialog, setDialog] = useState<'release' | 'rollback' | null>(null);
  const [token, setToken] = useState<{ token: string; how: string } | null>(null);
  const inProduction = w.status === 'in_production';
  const canRaise = releaseLevels(w).length > 0;
  const canLower = rollbackLevels(w).length > 0;
  return (
    <Card aria-labelledby="prod-control">
      <CardHeader
        titleId="prod-control"
        title="Autonomy"
        description={`The worker reads its level at least every ${String(w.poll_seconds)} seconds and acts at the level it reads.`}
        actions={
          canOperate ? (
            <span className={s.row}>
              <Button
                variant="primary"
                size="sm"
                leadingIcon={<Rocket aria-hidden="true" />}
                disabled={!canRaise}
                onClick={() => setDialog('release')}
              >
                {inProduction ? 'Raise the level' : 'Release'}
              </Button>
              {inProduction ? (
                <Button
                  size="sm"
                  variant="danger"
                  leadingIcon={<Undo2 aria-hidden="true" />}
                  disabled={!canLower}
                  onClick={() => setDialog('rollback')}
                >
                  Roll back
                </Button>
              ) : null}
            </span>
          ) : null
        }
      />
      <CardBody className={s.stackSm}>
        <div className={styles.figures}>
          <div className={styles.figure}>
            <span className={styles.figureLabel}>Current level</span>
            <span className={styles.figureValue}>
              {w.autonomy_level === null ? 'Not released' : `Level ${String(w.autonomy_level)}`}
            </span>
            {w.autonomy_level !== null ? (
              <span className={s.xs}>{w.levels[String(w.autonomy_level)]}</span>
            ) : null}
          </div>
          <div className={styles.figure}>
            <span className={styles.figureLabel}>Level the worker confirmed</span>
            <span className={styles.figureValue}>
              {w.confirmed_level === null ? 'Not yet' : `Level ${String(w.confirmed_level)}`}
            </span>
            {w.confirmed_at ? (
              <span className={s.xs}>
                Read <Timestamp value={w.confirmed_at} />
              </span>
            ) : null}
            {w.confirmed_level !== null &&
            w.autonomy_level !== null &&
            w.confirmed_level !== w.autonomy_level ? (
              <Badge tone="warning">Not yet confirmed at the current level</Badge>
            ) : null}
          </div>
          <div className={styles.figure}>
            <span className={styles.figureLabel}>Certified up to</span>
            <span className={styles.figureValue}>
              {w.certificate ? `Level ${String(w.certificate.max_level)}` : 'No certificate'}
            </span>
          </div>
        </div>
        {canOperate && !canRaise && !w.release_blocked ? (
          <p className={`${s.small} ${s.muted}`}>
            {inProduction
              ? 'The worker is at the highest level its certificate covers.'
              : 'No level can be released now.'}
          </p>
        ) : null}
        {!canOperate ? (
          <p className={`${s.small} ${s.muted}`}>
            People who operate Digital Workers on this project release and roll back.
          </p>
        ) : null}
      </CardBody>
      {dialog ? (
        <LevelDialog
          worker={w}
          mode={dialog}
          onClose={() => setDialog(null)}
          onToken={(t, how) => setToken({ token: t, how })}
        />
      ) : null}
      {token ? (
        <TokenDialog token={token.token} how={token.how} onClose={() => setToken(null)} />
      ) : null}
    </Card>
  );
}

function LevelDialog({
  worker: w,
  mode,
  onClose,
  onToken,
}: {
  worker: WorkerDetail;
  mode: 'release' | 'rollback';
  onClose: () => void;
  onToken: (token: string, how: string) => void;
}) {
  const release = useReleaseWorker(w.id);
  const rollback = useRollbackWorker(w.id);
  const m = mode === 'release' ? release : rollback;
  const levels = mode === 'release' ? releaseLevels(w) : rollbackLevels(w);
  const [level, setLevel] = useState('');
  const [reason, setReason] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const client = levelErrors(level, reason);
  const errors = mergeFieldErrors(client, m.error, submitted);
  const inProduction = w.status === 'in_production';
  const title =
    mode === 'rollback' ? 'Roll back' : inProduction ? 'Raise the level' : 'Release to production';
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title={title}
      description={
        mode === 'rollback'
          ? 'The level drops now and takes effect when the worker next reads it.'
          : `The certificate covers up to level ${String(w.certificate?.max_level ?? '—')}.`
      }
      submitLabel={mode === 'rollback' ? 'Roll back' : inProduction ? 'Raise' : 'Release'}
      tone={mode === 'rollback' ? 'danger' : 'default'}
      pending={m.isPending}
      error={m.error}
      fields={['level', 'reason']}
      onSubmit={() => {
        setSubmitted(true);
        if (hasErrors(client)) return;
        const body = { level: Number(level), reason: reason.trim() };
        if (mode === 'release') {
          release.mutate(
            // The token exists only in this hand-over: it is never cached or stored.
            { body, onToken },
            {
              onSuccess: () => {
                toast.success(
                  inProduction ? `Raised to level ${level}` : `Released at level ${level}`,
                );
                onClose();
              },
            },
          );
        } else {
          rollback.mutate(body, {
            onSuccess: () => {
              toast.success(`Rolled back to level ${level}`);
              onClose();
            },
          });
        }
      }}
    >
      <Field label="Level" required error={errors.level}>
        <Select
          options={levels.map((l) => ({ value: String(l), label: levelLabel(w.levels, l) }))}
          value={level}
          onValueChange={(v) => {
            setLevel(v);
            if (m.error) m.reset();
          }}
          placeholder="Choose the level"
        />
      </Field>
      <Field label="Reason" required error={errors.reason} help="Recorded in the autonomy history.">
        <Textarea
          value={reason}
          onChange={(e) => {
            setReason(e.target.value);
            if (m.error) m.reset();
          }}
        />
      </Field>
    </FormDialog>
  );
}

/** Shows the worker's token once. Closing the dialog drops it; it cannot be shown again. */
function TokenDialog({ token, how, onClose }: { token: string; how: string; onClose: () => void }) {
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        title="The worker's token"
        description="Shown once. Copy it now and give it to the worker; it cannot be shown again."
      >
        <DialogBody>
          <Callout tone="warning" title="Shown once">
            The platform keeps only a hash of it. If it is lost, the worker cannot read its level or
            report; it is not recoverable from this page.
          </Callout>
          <div className={styles.tokenRow}>
            <Mono className={styles.token}>{token}</Mono>
            <CopyButton value={token} label="Copy the token" />
          </div>
          {how ? <p className={s.small}>{how}</p> : null}
        </DialogBody>
        <DialogFooter>
          <Button variant="primary" onClick={onClose}>
            I have copied it
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ---------------------------------------------------------------- monitoring

function WindowCard({ monitor: m }: { monitor: Monitor }) {
  const w = m.window;
  return (
    <Card aria-labelledby="prod-window">
      <CardHeader
        titleId="prod-window"
        title="What the worker reports"
        description={
          w.reports === 0 ? 'No reports yet.' : `The last ${w.reports.toLocaleString()} reports.`
        }
        actions={
          m.last_report_at ? (
            <span className={`${s.xs} ${s.muted}`}>
              Last report <Timestamp value={m.last_report_at} />
            </span>
          ) : null
        }
      />
      <CardBody className={s.stackSm}>
        {!w.enough ? (
          <Callout tone="info" title="Too few reports">
            {w.reports.toLocaleString()} of the {w.min_reports} reports needed before drift and
            rates are judged. Figures below are shown, but no alert is raised on them yet.
          </Callout>
        ) : null}
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label="Contract measures"
        >
          <table className={styles.table}>
            <caption className="sr-only">
              Each outcome contract measure: mean over the window against its target and tolerance,
              reports and drift
            </caption>
            <thead>
              <tr>
                <th scope="col">Measure</th>
                <th scope="col" className={styles.num}>
                  Mean
                </th>
                <th scope="col" className={styles.num}>
                  Target
                </th>
                <th scope="col" className={styles.num}>
                  Tolerance
                </th>
                <th scope="col">Direction</th>
                <th scope="col" className={styles.num}>
                  Reports
                </th>
                <th scope="col">Drift</th>
              </tr>
            </thead>
            <tbody>
              {w.measures.length === 0 ? (
                <tr>
                  <td colSpan={7}>The outcome contract has no measures yet.</td>
                </tr>
              ) : (
                w.measures.map((x) => (
                  <tr key={x.name} className={x.drift ? styles.over : undefined}>
                    <th scope="row">{x.title}</th>
                    <td className={styles.num}>
                      {x.mean === null ? 'No values' : `${num(x.mean, 2)} ${x.unit}`}
                    </td>
                    <td className={styles.num}>
                      {num(x.target, 2)} {x.unit}
                    </td>
                    <td className={styles.num}>± {num(x.tolerance, 2)}</td>
                    <td>
                      {x.direction === 'lower_is_better' ? 'Lower is better' : 'Higher is better'}
                    </td>
                    <td className={styles.num}>{x.reports.toLocaleString()}</td>
                    <td>
                      {x.drift ? (
                        <StatusPill tone="danger">Drift</StatusPill>
                      ) : x.reports < w.min_reports ? (
                        <StatusPill tone="neutral">Too few reports</StatusPill>
                      ) : (
                        <StatusPill tone="success">Within tolerance</StatusPill>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label="Rates"
        >
          <table className={styles.table}>
            <caption className="sr-only">
              Override, error and escalation rates over the window against their limits
            </caption>
            <thead>
              <tr>
                <th scope="col">Rate</th>
                <th scope="col" className={styles.num}>
                  Now
                </th>
                <th scope="col" className={styles.num}>
                  Limit
                </th>
                <th scope="col">State</th>
              </tr>
            </thead>
            <tbody>
              <RateRow
                label="Reversed by people (override)"
                value={w.override_rate}
                limit={w.max_override_rate}
                enough={w.enough}
              />
              <RateRow
                label="In error"
                value={w.error_rate}
                limit={w.max_error_rate}
                enough={w.enough}
              />
              <RateRow
                label="Handed to a person (escalation)"
                value={w.escalation_rate}
                enough={w.enough}
              />
            </tbody>
          </table>
        </div>
        {w.findings.length > 0 ? (
          <div>
            <h3 className={styles.subheading}>Findings now</h3>
            <ul className={styles.list}>
              {w.findings.map((f) => (
                <li key={`${f.kind}:${f.key}`}>{f.message}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </CardBody>
    </Card>
  );
}

function RateRow({
  label,
  value,
  limit,
  enough,
}: {
  label: string;
  value: number | null;
  limit?: number;
  enough: boolean;
}) {
  const over = value !== null && limit !== undefined && value > limit;
  return (
    <tr className={over && enough ? styles.over : undefined}>
      <th scope="row">{label}</th>
      <td className={styles.num}>{value === null ? 'No reports' : pct(value, 1)}</td>
      <td className={styles.num}>{limit === undefined ? '—' : pct(limit, 1)}</td>
      <td>
        {value === null ? (
          <StatusPill tone="neutral">No reports</StatusPill>
        ) : limit === undefined ? (
          <StatusPill tone="neutral">No limit</StatusPill>
        ) : !enough ? (
          <StatusPill tone="neutral">Too few reports</StatusPill>
        ) : over ? (
          <StatusPill tone="danger">Above the limit</StatusPill>
        ) : (
          <StatusPill tone="success">Within the limit</StatusPill>
        )}
      </td>
    </tr>
  );
}

function AlertsCard({
  worker: w,
  alerts,
  canOperate,
}: {
  worker: WorkerDetail;
  alerts: WorkerAlert[];
  canOperate: boolean;
}) {
  const ack = useAcknowledgeAlert(w.id);
  const open = alerts.filter((a) => a.status === 'open');
  const done = alerts.filter((a) => a.status !== 'open');
  return (
    <Card aria-labelledby="prod-alerts">
      <CardHeader
        titleId="prod-alerts"
        title={`Alerts (${String(open.length)} open)`}
        description={`Alerts go to the owner, ${w.owner.name ?? 'unknown'}. One stays open per finding until acknowledged.`}
      />
      <CardBody className={s.stackSm}>
        <FormError error={ack.error} />
        {alerts.length === 0 ? (
          <p className={s.small}>No alerts.</p>
        ) : (
          <ul className={styles.plainList} aria-label="Alerts, newest first">
            {[...open, ...done].map((a) => (
              <li key={a.id} className={s.stackSm}>
                <span className={s.row}>
                  {a.status === 'open' ? (
                    <StatusPill tone="danger">Open</StatusPill>
                  ) : (
                    <StatusPill tone="neutral">Acknowledged</StatusPill>
                  )}
                  <span className={s.cellPrimary}>{alertKind(a.kind)}</span>
                  <span className={`${s.xs} ${s.muted}`}>
                    <Timestamp value={a.created_at} />
                  </span>
                </span>
                <span className={s.small}>{a.message}</span>
                {a.status !== 'open' && a.acknowledged_by ? (
                  <span className={`${s.xs} ${s.muted}`}>
                    Acknowledged by {a.acknowledged_by}
                    {a.acknowledged_at ? (
                      <>
                        {' '}
                        <Timestamp value={a.acknowledged_at} />
                      </>
                    ) : null}
                  </span>
                ) : null}
                {a.status === 'open' && canOperate ? (
                  <div>
                    <Button
                      size="sm"
                      loading={ack.isPending && ack.variables === a.id}
                      onClick={() =>
                        ack.mutate(a.id, {
                          onSuccess: () => toast.success('Alert acknowledged'),
                        })
                      }
                    >
                      Acknowledge: {alertKind(a.kind)}
                    </Button>
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </CardBody>
    </Card>
  );
}

function HistoryCard({ worker: w }: { worker: WorkerDetail }) {
  return (
    <Card aria-labelledby="prod-history">
      <CardHeader
        titleId="prod-history"
        title="Autonomy history"
        description="Every release, raise and rollback, newest first. Rollbacks the platform made after a guardrail breach show as automatic."
      />
      <CardBody>
        {w.autonomy_changes.length === 0 ? (
          <p className={s.small}>Not released yet.</p>
        ) : (
          <div
            className={styles.tableWrap}
            // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
            tabIndex={0}
            role="region"
            aria-label="Autonomy history"
          >
            <table className={styles.table}>
              <caption className="sr-only">
                Autonomy changes: when, what, from and to level, by whom and why
              </caption>
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Change</th>
                  <th scope="col">Level</th>
                  <th scope="col">By</th>
                  <th scope="col">Reason</th>
                </tr>
              </thead>
              <tbody>
                {w.autonomy_changes.map((c, i) => (
                  <tr key={`${c.at}-${String(i)}`}>
                    <td>
                      <Timestamp value={c.at} />
                    </td>
                    <th scope="row">
                      {c.kind === 'automatic_rollback' ? (
                        <Badge tone="danger">{changeLabel(c)}</Badge>
                      ) : (
                        changeLabel(c)
                      )}
                    </th>
                    <td>
                      {c.from_level ?? '—'} → {c.to_level}
                    </td>
                    <td>{c.by ?? '—'}</td>
                    <td>{c.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CardBody>
    </Card>
  );
}
