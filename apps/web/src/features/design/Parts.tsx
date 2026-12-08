import { ArrowRight } from 'lucide-react';
import type { ReactNode } from 'react';
import type { ConceptLink, MappingConceptCoverage } from '@/api/design-types';
import { Badge, Callout, Mono } from '@/ui';
import s from '../shared.module.css';
import styles from './Design.module.css';
import { CONCEPT_VIA, confidenceText } from './model';

/** A confidence score as a bar with the number; the threshold is marked when known. */
export function ConfidenceMeter({
  value,
  threshold,
  label,
}: {
  value: number | null;
  threshold: number | null;
  label: string;
}) {
  if (value === null) return <span>Not scored</span>;
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100);
  const lowText = threshold !== null && value < threshold ? `below ${threshold.toFixed(2)}` : null;
  return (
    <span className={styles.meter} data-low={lowText !== null}>
      <span
        className={styles.meterTrack}
        role="meter"
        aria-label={`Confidence for ${label}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-valuetext={`${confidenceText(value)}${lowText ? `, ${lowText} (the review threshold)` : ''}`}
      >
        <span className={styles.meterFill} style={{ width: `${String(pct)}%` }} />
        {threshold !== null ? (
          <span
            className={styles.meterThreshold}
            style={{ left: `${String(Math.round(threshold * 100))}%` }}
            aria-hidden="true"
          />
        ) : null}
      </span>
      <span className={styles.meterValue}>{value.toFixed(2)}</span>
      {lowText ? <span className={s.xs}>{lowText}</span> : null}
    </span>
  );
}

/** Source on the left, target on the right. */
export function Pair({
  source,
  target,
  retire = false,
  targetLabel = 'Target',
}: {
  source: ReactNode;
  target: ReactNode;
  retire?: boolean;
  targetLabel?: string;
}) {
  return (
    <div className={styles.pair}>
      <section className={styles.pairSide} aria-label="Source">
        <span className={styles.pairLabel}>Source</span>
        {source}
      </section>
      <ArrowRight className={styles.pairArrow} aria-hidden="true" />
      <section className={styles.pairSide} data-retire={retire} aria-label={targetLabel}>
        <span className={styles.pairLabel}>{targetLabel}</span>
        {target}
      </section>
    </div>
  );
}

/**
 * A mapping's link through the domain ontology as three steps: source element → concept attribute →
 * target element. A side that is not bound says so in words, not only by colour.
 */
export function ConceptPath({
  concept,
  noLink,
}: {
  concept: ConceptLink | null | undefined;
  noLink: string | null;
}) {
  if (!concept) {
    return (
      <p className={`${s.muted} ${s.small}`}>
        {noLink ?? 'No concept link: neither column is bound to a concept attribute.'}
      </p>
    );
  }
  const via = CONCEPT_VIA[concept.via];
  return (
    <>
      <span>
        <Badge tone={via.tone}>{via.label}</Badge>
      </span>
      <ol className={styles.conceptPath} aria-label="Source element, concept and target element">
        <li className={styles.conceptStep}>
          <span className={styles.pairLabel}>Source element</span>
          {concept.source_element ? (
            <Mono className={s.small}>{concept.source_element}</Mono>
          ) : (
            <span className={s.muted}>Not bound to the concept</span>
          )}
        </li>
        <li className={styles.conceptStep} data-concept="true">
          <span className={styles.pairLabel}>Concept</span>
          <Mono className={s.small}>
            {concept.id}.{concept.attribute}
          </Mono>
        </li>
        <li className={styles.conceptStep}>
          <span className={styles.pairLabel}>Target element</span>
          {concept.target_element ? (
            <Mono className={s.small}>{concept.target_element}</Mono>
          ) : (
            <span className={s.muted}>Not bound to the concept</span>
          )}
        </li>
      </ol>
      {noLink ? <p className={`${s.muted} ${s.xs}`}>{noLink}</p> : null}
    </>
  );
}

/** How many mappings link source element, concept and target element, and how many do not. */
export function ConceptCoverage({ coverage }: { coverage: MappingConceptCoverage }) {
  const total =
    coverage.ontology + coverage.source_binding + coverage.target_binding + coverage.none;
  if (total === 0) return null;
  const partial = coverage.source_binding + coverage.target_binding;
  const cross = coverage.pattern === 'cross_product';
  const tone = cross && coverage.ontology < total ? 'warning' : 'info';
  return (
    <Callout
      tone={tone}
      title={`${coverage.ontology.toLocaleString()} of ${total.toLocaleString()} mappings linked through the ontology`}
    >
      <p className={s.small}>
        {partial.toLocaleString()} bound on one side only, {coverage.none.toLocaleString()} with no
        concept link.
        {cross
          ? ' This is a cross-product migration: mappings without a full concept link are flagged for a person to check.'
          : ''}
      </p>
    </Callout>
  );
}
