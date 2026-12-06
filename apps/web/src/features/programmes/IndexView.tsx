import { History, Lock, Scale } from 'lucide-react';
import { useState } from 'react';
import { useMciVersions, useRecalibration } from '@/api/programmes';
import type {
  MciVersion,
  MciVersions,
  ProgrammeDetail,
  Recalibration,
} from '@/api/programmes-types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormError } from '@/app/FormError';
import { mergeFieldErrors, reasonError } from '@/lib/forms';
import {
  Badge,
  Button,
  Callout,
  Card,
  CardBody,
  CardHeader,
  EmptyState,
  Field,
  KeyValueList,
  Select,
  Skeleton,
  StatusPill,
  Textarea,
  Timestamp,
} from '@/ui';
import s from '../shared.module.css';
import {
  bandInfo,
  basisNumber,
  fmt,
  formatCorrelation,
  formatWeight,
  SKIPPED_LABELS,
  versionSource,
  weightChange,
} from './model';
import styles from './Programmes.module.css';

/**
 * Complexity Index versions (I14, E18.F2.S3): every weights version, newest first, with what
 * changed; the contracted bands; and, for the programme owner, recalibration from actual effort
 * after a wave.
 */
export function IndexView({ programme }: { programme: ProgrammeDetail }) {
  const q = useMciVersions(programme.id);
  if (q.isPending) return <Skeleton height="18rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load the index versions"
        onRetry={() => void q.refetch()}
        retrying={q.isFetching}
      />
    );
  }
  const v = q.data;
  return (
    <div className={s.stack}>
      <VersionsCard programme={programme} versions={v} />
      {v.can_manage ? <RecalibrateCard programme={programme} versions={v} /> : null}
      <ContractsCard versions={v} />
    </div>
  );
}

function useLabels(programme: ProgrammeDetail) {
  const measures = programme.mci.measures;
  const label = (key: string) => measures.find((m) => m.key === key)?.label ?? key;
  const wave = (key: string | null) =>
    key === null ? null : (programme.waves.find((w) => w.key === key)?.name ?? key);
  return { measures, label, wave };
}

// ---------- Versions ----------

function VersionsCard({
  programme,
  versions: v,
}: {
  programme: ProgrammeDetail;
  versions: MciVersions;
}) {
  const { measures, wave } = useLabels(programme);
  const list = v.versions;
  // The versions are newest first, so a version's predecessor is the next one in the list.
  const previous = (i: number): MciVersion | undefined => list[i + 1];
  return (
    <Card flush aria-labelledby="index-versions-head">
      <CardHeader
        titleId="index-versions-head"
        title="Index versions"
        description="Every set of weights is a numbered, dated version. Versions are never changed: a change in set-up or a recalibration adds a new one."
      />
      {list.length === 0 ? (
        <CardBody className={s.stackSm}>
          <Callout tone="info" title="No version stored yet">
            The current weights are the programme’s starting assumptions. They are stored as version
            1 before the first change.
          </Callout>
          <WeightsTable
            label="Current weights"
            caption="The starting weight of each measure"
            rows={measures.map((m) => ({
              key: m.key,
              label: m.label,
              value: v.current.weights[m.key],
            }))}
          />
        </CardBody>
      ) : (
        <>
          <div
            className={styles.tableWrap}
            // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
            tabIndex={0}
            role="region"
            aria-label="Version history"
          >
            <table className={styles.table}>
              <caption className="sr-only">
                Weights versions, newest first, with where each came from, who stored it, when and
                why
              </caption>
              <thead>
                <tr>
                  <th scope="col">Version</th>
                  <th scope="col">Source</th>
                  <th scope="col">Stored</th>
                  <th scope="col">Reason</th>
                  <th scope="col">Basis</th>
                </tr>
              </thead>
              <tbody>
                {list.map((x) => {
                  const src = versionSource(x.source);
                  return (
                    <tr key={x.number}>
                      <th scope="row">
                        <span className={s.cellStack}>
                          <span>Version {x.number}</span>
                          {x.number === v.current_version ? (
                            <Badge tone="accent">Current</Badge>
                          ) : null}
                        </span>
                      </th>
                      <td>
                        <span className={s.cellStack}>
                          <span>{src.label}</span>
                          <span className={`${s.xs} ${s.muted}`}>{src.meaning}</span>
                        </span>
                      </td>
                      <td>
                        <span className={s.cellStack}>
                          <span>{x.created_by ?? 'Unknown user'}</span>
                          {x.created_at ? (
                            <Timestamp value={x.created_at} format="absolute" />
                          ) : null}
                        </span>
                      </td>
                      <td>{x.reason}</td>
                      <td>
                        <VersionBasis version={x} waveName={wave(x.after_wave)} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <CardBody className={s.stackSm}>
            <h3 className={s.cellPrimary} id="index-weights-head">
              Weights by version
            </h3>
            <p className={`${s.small} ${s.muted}`}>
              Each weight is the share of the score its measure carries; the weights add up to 1.
              The change is against the version before.
            </p>
            <div
              className={styles.tableWrap}
              // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
              // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
              tabIndex={0}
              role="region"
              aria-labelledby="index-weights-head"
            >
              <table className={styles.table}>
                <caption className="sr-only">
                  The weight of each measure in each version, newest first, with the change from the
                  version before
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Measure</th>
                    {list.map((x) => (
                      <th key={x.number} scope="col" className={styles.num}>
                        Version {x.number}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {measures.map((m) => (
                    <tr key={m.key}>
                      <th scope="row">{m.label}</th>
                      {list.map((x, i) => {
                        const before = previous(i);
                        const change = before
                          ? weightChange(before.weights[m.key], x.weights[m.key])
                          : null;
                        return (
                          <td key={x.number} className={styles.num}>
                            <span className={s.cellStack}>
                              <span>{formatWeight(x.weights[m.key])}</span>
                              {change !== null ? (
                                <span className={`${s.xs} ${s.muted}`}>
                                  {change}
                                  {change !== 'No change' && change !== '—'
                                    ? ` from v${String(before?.number ?? '')}`
                                    : ''}
                                </span>
                              ) : null}
                            </span>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardBody>
        </>
      )}
    </Card>
  );
}

function VersionBasis({ version: x, waveName }: { version: MciVersion; waveName: string | null }) {
  if (x.source !== 'recalibration') return <span className={s.muted}>—</span>;
  const samples = basisNumber(x.basis, 'samples');
  const blend = basisNumber(x.basis, 'blend');
  const fit = x.basis.fit as
    { correlation_before?: number | null; correlation_after?: number | null } | undefined;
  return (
    <span className={s.cellStack}>
      {waveName ? <span>Actual effort up to {waveName}</span> : null}
      {samples !== null ? <span>{samples} customer(s) in the fit</span> : null}
      {blend !== null ? <span>Fitted weights blended in at {fmt(blend * 100)}%</span> : null}
      {fit ? (
        <span>
          Correlation of score and effort {formatCorrelation(fit.correlation_before)} →{' '}
          {formatCorrelation(fit.correlation_after)}
        </span>
      ) : null}
    </span>
  );
}

function WeightsTable({
  label,
  caption,
  rows,
}: {
  label: string;
  caption: string;
  rows: { key: string; label: string; value: number | undefined }[];
}) {
  return (
    <div
      className={styles.tableWrap}
      // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      role="region"
      aria-label={label}
    >
      <table className={styles.table}>
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Measure</th>
            <th scope="col" className={styles.num}>
              Weight
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key}>
              <th scope="row">{r.label}</th>
              <td className={styles.num}>{formatWeight(r.value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ---------- Recalibration ----------

function RecalibrateCard({
  programme,
  versions: v,
}: {
  programme: ProgrammeDetail;
  versions: MciVersions;
}) {
  const preview = useRecalibration(programme.id);
  const apply = useRecalibration(programme.id);
  const [wave, setWave] = useState('');
  const [waveTouched, setWaveTouched] = useState(false);
  const [reason, setReason] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const [stored, setStored] = useState<Recalibration | null>(null);
  const waves = programme.waves;
  const waveError = wave ? undefined : 'Choose the wave whose actual effort informs the fit.';
  const reasonProblem = reasonError(reason);
  const errors = mergeFieldErrors<'reason' | 'after_wave'>(
    reasonProblem ? { reason: reasonProblem } : {},
    apply.error,
    submitted,
  );
  const p = preview.data;
  // A preview belongs to the wave it was asked for; changing the wave asks again.
  const current = p?.after_wave === wave ? p : null;
  const next = (v.current_version ?? 1) + 1;

  return (
    <Card aria-labelledby="index-recal-head">
      <CardHeader
        titleId="index-recal-head"
        title="Recalibrate from actual effort"
        description="Fit the weights to the hours customers actually took, up to and including a wave. Preview first: nothing is stored until you apply with a reason. Contracted bands never change."
      />
      <CardBody className={s.stack}>
        <div role="status" aria-live="polite">
          {stored?.version ? (
            <Callout tone="success" title={`Version ${String(stored.version.number)} stored`}>
              The proposed weights are now the programme’s weights. Bands that are not contracted
              follow them; the fleet and programme view are refreshed.
            </Callout>
          ) : null}
        </div>
        {waves.length === 0 ? (
          <Callout tone="info" title="No programme waves">
            Add programme waves in Set-up and run the portfolio planner first: the fit uses
            customers the latest plan placed in a wave.
          </Callout>
        ) : (
          <form
            noValidate
            aria-label="Preview a recalibration"
            onSubmit={(e) => {
              e.preventDefault();
              setWaveTouched(true);
              if (!wave) return;
              setStored(null);
              apply.reset();
              setSubmitted(false);
              preview.mutate({ after_wave: wave, apply: false });
            }}
            className={s.row}
          >
            <Field
              label="Use actual effort up to and including"
              error={waveTouched ? waveError : undefined}
              required
            >
              <Select
                options={waves.map((w) => ({ value: w.key, label: `${w.name} (${w.key})` }))}
                value={wave || undefined}
                onValueChange={(k) => {
                  setWave(k);
                  setWaveTouched(true);
                }}
                placeholder="Choose a wave…"
              />
            </Field>
            <Button
              type="submit"
              leadingIcon={<Scale aria-hidden="true" />}
              loading={preview.isPending}
            >
              Preview
            </Button>
          </form>
        )}
        <FormError error={preview.error} fields={['after_wave']} />
        <div aria-live="polite">
          {current ? <RecalibrationPreview programme={programme} proposal={current} /> : null}
        </div>
        {current?.can_apply ? (
          <form
            noValidate
            aria-label="Apply the recalibration"
            className={s.stackSm}
            onSubmit={(e) => {
              e.preventDefault();
              setSubmitted(true);
              if (reasonProblem) return;
              apply.mutate(
                { after_wave: current.after_wave, apply: true, reason: reason.trim() },
                {
                  onSuccess: (r) => {
                    setStored(r);
                    setReason('');
                    setSubmitted(false);
                    preview.reset();
                  },
                },
              );
            }}
          >
            <Field
              label="Reason for the new weights"
              help="At least 10 characters. Recorded with the version and in the audit log."
              error={errors.reason}
              required
            >
              <Textarea
                rows={3}
                maxLength={2000}
                value={reason}
                onChange={(e) => {
                  setReason(e.target.value);
                  if (apply.error) apply.reset();
                }}
              />
            </Field>
            <FormError error={apply.error} fields={['reason']} />
            <span className={s.row}>
              <Button type="submit" variant="primary" loading={apply.isPending}>
                Apply as version {next}
              </Button>
              <span className={`${s.xs} ${s.muted}`}>
                The fit is run again when you apply, on the data as it is then.
              </span>
            </span>
          </form>
        ) : null}
      </CardBody>
    </Card>
  );
}

function RecalibrationPreview({
  programme,
  proposal: p,
}: {
  programme: ProgrammeDetail;
  proposal: Recalibration;
}) {
  const { measures, wave } = useLabels(programme);
  const skipped = Object.entries(p.skipped).filter(([, n]) => n > 0);
  return (
    <section aria-labelledby="index-proposal-head" className={s.stack}>
      <h3 id="index-proposal-head" className={s.cellPrimary}>
        Proposal after {wave(p.after_wave)}
      </h3>
      <KeyValueList
        items={[
          {
            key: 'waves',
            label: 'Waves included',
            value: p.waves_included.map((k) => wave(k)).join(', '),
          },
          {
            key: 'plan',
            label: 'Waves as placed by',
            value:
              p.plan_number !== null
                ? `Portfolio plan ${String(p.plan_number)}`
                : 'No portfolio plan yet',
          },
          {
            key: 'samples',
            label: 'Customers in the fit',
            value: `${String(p.samples)} (at least ${String(p.min_samples)} needed)`,
          },
          {
            key: 'skipped',
            label: 'Customers left out',
            value:
              skipped.length === 0 ? (
                'None'
              ) : (
                <ul className={styles.plainList}>
                  {skipped.map(([k, n]) => (
                    <li key={k}>
                      {SKIPPED_LABELS[k] ?? k}: {n}
                    </li>
                  ))}
                </ul>
              ),
          },
          {
            key: 'from',
            label: 'Current weights',
            value:
              p.current_version !== null
                ? `Version ${String(p.current_version)}`
                : 'Starting assumptions (not stored yet)',
          },
        ]}
      />
      {!p.can_apply ? (
        <Callout tone="warning" title="This proposal cannot be applied">
          {p.reason}
        </Callout>
      ) : (
        <>
          <div
            className={styles.tableWrap}
            // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
            tabIndex={0}
            role="region"
            aria-label="Proposed weights"
          >
            <table className={styles.table}>
              <caption className="sr-only">
                Current, fitted and proposed weight of each measure, and the change
              </caption>
              <thead>
                <tr>
                  <th scope="col">Measure</th>
                  <th scope="col" className={styles.num}>
                    Current
                  </th>
                  <th scope="col" className={styles.num}>
                    Fitted
                  </th>
                  <th scope="col" className={styles.num}>
                    Proposed
                  </th>
                  <th scope="col" className={styles.num}>
                    Change
                  </th>
                </tr>
              </thead>
              <tbody>
                {measures.map((m) => (
                  <tr key={m.key}>
                    <th scope="row">{m.label}</th>
                    <td className={styles.num}>{formatWeight(p.current_weights[m.key])}</td>
                    <td className={styles.num}>{formatWeight(p.fitted_weights?.[m.key])}</td>
                    <td className={styles.num}>{formatWeight(p.proposed_weights?.[m.key])}</td>
                    <td className={styles.num}>
                      {weightChange(p.current_weights[m.key], p.proposed_weights?.[m.key])}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <dl className={styles.facts}>
            <div>
              <dt>Blend</dt>
              <dd>
                {p.blend !== undefined ? `${fmt(p.blend * 100)}%` : '—'}
                <span className={`${s.xs} ${s.muted}`}>
                  {' '}
                  Share of the fitted weights in the proposal: customers ÷ (customers + 10), so a
                  small fleet moves the weights only a little.
                </span>
              </dd>
            </div>
            <div>
              <dt>Correlation of score and actual effort</dt>
              <dd>
                {formatCorrelation(p.fit?.correlation_before)} now,{' '}
                {formatCorrelation(p.fit?.correlation_after)} with the proposal
                <span className={`${s.xs} ${s.muted}`}>
                  {' '}
                  From −1 to 1; closer to 1 means the score ranks customers by effort better.
                </span>
              </dd>
            </div>
            {p.intercept_hours !== undefined ? (
              <div>
                <dt>Base effort</dt>
                <dd>
                  {fmt(p.intercept_hours)} hours
                  <span className={`${s.xs} ${s.muted}`}>
                    {' '}
                    The fitted effort of a customer whose measures are all at their low value.
                  </span>
                </dd>
              </div>
            ) : null}
            {p.method ? (
              <div>
                <dt>Method</dt>
                <dd>{p.method}</dd>
              </div>
            ) : null}
          </dl>
          <BandChanges proposal={p} />
        </>
      )}
    </section>
  );
}

function BandChanges({ proposal: p }: { proposal: Recalibration }) {
  const changes = p.band_changes ?? [];
  return (
    <section aria-labelledby="index-bands-head" className={s.stackSm}>
      <h4 id="index-bands-head" className={s.cellPrimary}>
        Band changes ({changes.filter((c) => !c.contracted).length})
      </h4>
      {changes.length === 0 ? (
        <p className={`${s.small} ${s.muted}`}>No customer’s band would change.</p>
      ) : (
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label="Band changes"
        >
          <table className={styles.table}>
            <caption className="sr-only">
              Customers whose band the proposal would change, and contracted bands that are kept
            </caption>
            <thead>
              <tr>
                <th scope="col">Customer</th>
                <th scope="col">Band now</th>
                <th scope="col">Band with the proposal</th>
                <th scope="col" className={styles.num}>
                  Score
                </th>
              </tr>
            </thead>
            <tbody>
              {changes.map((c) => (
                <tr key={c.customer_id}>
                  <th scope="row">{c.customer}</th>
                  <td>
                    <StatusPill tone={bandInfo(c.from).tone}>{bandInfo(c.from).label}</StatusPill>
                  </td>
                  <td>
                    {c.contracted ? (
                      <Badge tone="neutral" icon={<Lock aria-hidden="true" />}>
                        Kept: contracted
                      </Badge>
                    ) : (
                      <StatusPill tone={bandInfo(c.to).tone}>{bandInfo(c.to).label}</StatusPill>
                    )}
                  </td>
                  <td className={styles.num}>
                    {c.contracted ? fmt(c.score_from) : `${fmt(c.score_from)} → ${fmt(c.score_to)}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ---------- Contracts ----------

function ContractsCard({ versions: v }: { versions: MciVersions }) {
  return (
    <Card flush aria-labelledby="index-contracts-head">
      <CardHeader
        titleId="index-contracts-head"
        title="Contracted bands"
        description="A contracted band, score and weights version are fixed for good. Planning, the programme view, the fleet and metering use them; later versions never change them."
      />
      {v.contracts.length === 0 ? (
        <CardBody>
          <EmptyState
            compact
            icon={<History />}
            title="No contracted bands"
            body="The programme owner contracts a customer’s band from the Fleet section."
          />
        </CardBody>
      ) : (
        <div
          className={styles.tableWrap}
          // A scrollable table must be reachable by keyboard (WCAG 2.1.1).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          role="region"
          aria-label="Contracted customers"
        >
          <table className={styles.table}>
            <caption className="sr-only">
              Each contracted customer’s band, score, weights version and contract reference
            </caption>
            <thead>
              <tr>
                <th scope="col">Customer</th>
                <th scope="col">Band</th>
                <th scope="col" className={styles.num}>
                  Score
                </th>
                <th scope="col" className={styles.num}>
                  Weights version
                </th>
                <th scope="col">Reference</th>
                <th scope="col">Contracted</th>
              </tr>
            </thead>
            <tbody>
              {v.contracts.map((c) => (
                <tr key={c.customer_id}>
                  <th scope="row">{c.customer}</th>
                  <td>
                    <StatusPill tone={bandInfo(c.band).tone}>{bandInfo(c.band).label}</StatusPill>
                  </td>
                  <td className={styles.num}>{fmt(c.score)}</td>
                  <td className={styles.num}>{c.weights_version}</td>
                  <td>{c.reference}</td>
                  <td>
                    <span className={s.cellStack}>
                      <span>{c.contracted_by ?? 'Unknown user'}</span>
                      {c.contracted_at ? (
                        <Timestamp value={c.contracted_at} format="absolute" />
                      ) : null}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
