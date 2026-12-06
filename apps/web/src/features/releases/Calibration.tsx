import { Gauge } from 'lucide-react';
import { useCalibration } from '@/api/releases';
import type { CalibrationReport, CalibrationSource } from '@/api/releases-types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { Badge, Card, CardBody, CardHeader, EmptyState, Skeleton, StatusPill } from '@/ui';
import s from '../shared.module.css';
import {
  binLabel,
  CALIBRATION_TERMS,
  directionInfo,
  formatGap,
  formatRate,
  formatScore,
} from './model';
import styles from './Releases.module.css';

/**
 * Confidence calibration (I14, E22.F1.S3): for each agent and platform rule that states a
 * confidence, how its confidence compares with what reviewers then decided, the reliability per
 * confidence bin and the accuracy at or above each review threshold. Counts and rates only.
 */
export function CalibrationSection() {
  const q = useCalibration();
  return (
    <Card aria-labelledby="releases-calibration">
      <CardHeader
        titleId="releases-calibration"
        title="Confidence calibration"
        description="Whether the confidence each agent or platform rule states matches what reviewers then decided. Use it to set review thresholds on evidence."
      />
      <CardBody className={s.stack}>
        {q.isPending ? (
          <Skeleton height="12rem" />
        ) : q.isError ? (
          <ApiErrorView
            error={q.error}
            title="Could not load the calibration report"
            onRetry={() => void q.refetch()}
            retrying={q.isFetching}
            compact
          />
        ) : (
          <CalibrationBody report={q.data} />
        )}
      </CardBody>
    </Card>
  );
}

function CalibrationBody({ report: r }: { report: CalibrationReport }) {
  const unscored = Object.entries(r.unscored);
  return (
    <>
      <div className={s.stackSm}>
        <p className={s.small}>
          <strong>How items are scored.</strong> {r.rule} Items without a recorded suggestion are
          counted as not scored, never guessed. Fewer than {r.min_items} scored items is marked as
          too few to trust.
        </p>
        <dl className={styles.terms}>
          {CALIBRATION_TERMS.map((t) => (
            <div key={t.term}>
              <dt>{t.term}</dt>
              <dd>{t.meaning}</dd>
            </div>
          ))}
        </dl>
      </div>
      {r.sources.length === 0 ? (
        <EmptyState
          compact
          icon={<Gauge />}
          title="No scored items yet"
          body="A source appears here once reviewers decide items on which it stated a confidence and a suggested option."
        />
      ) : (
        <>
          <SourcesTable sources={r.sources} />
          {r.sources.map((src, i) => (
            <SourceDetail key={`${src.kind}|${src.source}`} source={src} open={i === 0} />
          ))}
        </>
      )}
      <section aria-labelledby="calibration-unscored" className={s.stackSm}>
        <h3 id="calibration-unscored" className={styles.suiteHead}>
          Not scored
        </h3>
        <p className={`${s.small} ${s.muted}`}>
          Decided items that carry a confidence but no recorded suggestion, per source.
        </p>
        {unscored.length === 0 ? (
          <p className={s.small}>None.</p>
        ) : (
          <ul className={styles.list}>
            {unscored.map(([name, n]) => (
              <li key={name} className={s.small}>
                {name}: {n.toLocaleString()} item(s)
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}

function SourcesTable({ sources }: { sources: CalibrationSource[] }) {
  return (
    <div
      className={styles.tableWrap}
      // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      role="region"
      aria-label="Calibration by source"
    >
      <table className={styles.table}>
        <caption className="sr-only">
          Calibration by source, worst calibration first: scored items, confidence against accuracy,
          ECE, Brier score and direction
        </caption>
        <thead>
          <tr>
            <th scope="col">Source</th>
            <th scope="col" className={styles.num}>
              Scored items
            </th>
            <th scope="col" className={styles.num}>
              Right
            </th>
            <th scope="col" className={styles.num}>
              Mean confidence
            </th>
            <th scope="col" className={styles.num}>
              Accuracy
            </th>
            <th scope="col" className={styles.num}>
              Gap
            </th>
            <th scope="col" className={styles.num}>
              ECE
            </th>
            <th scope="col" className={styles.num}>
              Brier
            </th>
            <th scope="col">Direction</th>
          </tr>
        </thead>
        <tbody>
          {sources.map((x) => {
            const d = directionInfo(x.direction);
            return (
              <tr key={`${x.kind}|${x.source}`}>
                <th scope="row">
                  <span className={s.cellStack}>
                    <span>{x.source}</span>
                    <span className={`${s.xs} ${s.muted}`}>
                      {x.kind === 'agent' ? 'Agent' : 'Platform rule'}
                    </span>
                    {!x.enough_items ? <Badge tone="warning">Too few items to trust</Badge> : null}
                  </span>
                </th>
                <td className={styles.num}>{x.items.toLocaleString()}</td>
                <td className={styles.num}>{x.right.toLocaleString()}</td>
                <td className={styles.num}>{formatRate(x.mean_confidence)}</td>
                <td className={styles.num}>{formatRate(x.accuracy)}</td>
                <td className={styles.num}>{formatGap(x.mean_confidence, x.accuracy)}</td>
                <td className={styles.num}>{formatScore(x.ece)}</td>
                <td className={styles.num}>{formatScore(x.brier)}</td>
                <td>
                  <span className={s.cellStack}>
                    <StatusPill tone={d.tone}>{d.label}</StatusPill>
                    <span className={`${s.xs} ${s.muted}`}>{d.meaning}</span>
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** A rate as a bar, for sighted readers; the number beside it carries the meaning. */
function Bar({ value, kind }: { value: number | null; kind: 'confidence' | 'accuracy' }) {
  if (value === null) return null;
  return (
    <span className={styles.barTrack} aria-hidden="true">
      <span
        className={kind === 'confidence' ? styles.barConfidence : styles.barAccuracy}
        style={{ width: `${String(Math.max(0, Math.min(1, value)) * 100)}%` }}
      />
    </span>
  );
}

function SourceDetail({ source: x, open }: { source: CalibrationSource; open: boolean }) {
  const used = x.bins.filter((b) => b.items > 0);
  return (
    <details className={styles.sourceDetail} open={open}>
      <summary className={styles.sourceSummary}>
        {x.source}: reliability and thresholds
        {!x.enough_items ? ' (too few items to trust)' : ''}
      </summary>
      <div className={s.stackSm}>
        <h3 className={styles.suiteHead}>Reliability of {x.source}</h3>
        <p className={`${s.small} ${s.muted}`}>
          For each confidence bin with items: the mean confidence stated and how often the reviewer
          judged it right. A calibrated source has the two bars the same length.{' '}
          <span className={styles.legend}>
            <span className={styles.legendConfidence} aria-hidden="true" /> Mean confidence
          </span>{' '}
          <span className={styles.legend}>
            <span className={styles.legendAccuracy} aria-hidden="true" /> Accuracy
          </span>
        </p>
        {used.length === 0 ? (
          <p className={s.small}>No items in any bin.</p>
        ) : (
          <div
            className={styles.tableWrap}
            // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
            tabIndex={0}
            role="region"
            aria-label={`Reliability of ${x.source}`}
          >
            <table className={styles.table}>
              <caption className="sr-only">
                Mean confidence against accuracy per confidence bin for {x.source}
              </caption>
              <thead>
                <tr>
                  <th scope="col">Confidence bin</th>
                  <th scope="col" className={styles.num}>
                    Items
                  </th>
                  <th scope="col" className={styles.num}>
                    Mean confidence
                  </th>
                  <th scope="col" className={styles.num}>
                    Accuracy
                  </th>
                  <th scope="col" className={styles.num}>
                    Gap
                  </th>
                  <th scope="col">
                    <span className="sr-only">Bars</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {used.map((b) => (
                  <tr key={b.low}>
                    <th scope="row">{binLabel(b.low, b.high)}</th>
                    <td className={styles.num}>{b.items.toLocaleString()}</td>
                    <td className={styles.num}>{formatRate(b.mean_confidence)}</td>
                    <td className={styles.num}>{formatRate(b.accuracy)}</td>
                    <td className={styles.num}>{formatGap(b.mean_confidence, b.accuracy)}</td>
                    <td className={styles.bars}>
                      <Bar value={b.mean_confidence} kind="confidence" />
                      <Bar value={b.accuracy} kind="accuracy" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <h3 className={styles.suiteHead}>Accuracy at or above each threshold</h3>
        <p className={`${s.small} ${s.muted}`}>
          If items at or above a confidence skipped review, this is how often they would have been
          right.
        </p>
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label={`Thresholds of ${x.source}`}
        >
          <table className={styles.table}>
            <caption className="sr-only">
              Items and accuracy at or above each confidence threshold for {x.source}
            </caption>
            <thead>
              <tr>
                <th scope="col">Confidence at or above</th>
                <th scope="col" className={styles.num}>
                  Items
                </th>
                <th scope="col" className={styles.num}>
                  Accuracy
                </th>
              </tr>
            </thead>
            <tbody>
              {x.thresholds.map((t) => (
                <tr key={t.threshold}>
                  <th scope="row">{String(Math.round(t.threshold * 100))}%</th>
                  <td className={styles.num}>{t.items.toLocaleString()}</td>
                  <td className={styles.num}>{formatRate(t.accuracy)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </details>
  );
}
