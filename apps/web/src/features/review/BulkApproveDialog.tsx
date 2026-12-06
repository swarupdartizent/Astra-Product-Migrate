import { useId, useState } from 'react';
import { isApiError } from '@/api/errors';
import { useBulkApprove, useReviewBulkPreview } from '@/api/runtime';
import type { ReviewBulkOut, ReviewBulkPreview, ReviewItem, ReviewPatternGroup } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormError } from '@/app/FormError';
import { mergeFieldErrors } from '@/lib/forms';
import {
  Button,
  Callout,
  CheckboxGroup,
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  Field,
  RadioCards,
  Skeleton,
  Textarea,
  type Choice,
} from '@/ui';
import s from '../shared.module.css';
import {
  BULK_MIN_ITEMS,
  BULK_MIN_NOTE,
  bulkSelection,
  complianceInfo,
  riskInfo,
  validateBulk,
  type BulkForm,
} from './model';
import styles from './Review.module.css';

const FIELDS = ['option', 'note', 'item_ids'] as const;

/**
 * Bulk approval of one evidence pattern (I14, E16.F1.S5). The reviewer sees the items that can be
 * approved together and those left out with the reason, keeps or unchecks items, picks one shared
 * option and gives one reason. All or nothing: if anything changed since the preview, nothing is
 * recorded, the API names the items and the preview is read again.
 */
export function BulkApproveDialog({
  projectId,
  group,
  onClose,
  onDone,
}: {
  projectId: string;
  group: ReviewPatternGroup;
  onClose: () => void;
  onDone: (out: ReviewBulkOut) => void;
}) {
  const preview = useReviewBulkPreview(projectId, group.pattern_key);
  const approve = useBulkApprove(projectId);
  const formId = useId();
  const [f, setF] = useState<BulkForm>({ option: '', note: '', unchecked: [] });
  const [submitted, setSubmitted] = useState(false);
  const [conflict, setConflict] = useState<string | null>(null);
  const p = preview.data;
  const pending = approve.isPending;
  const option = f.option || (p?.options.length === 1 ? (p.options[0] ?? '') : '');
  const form: BulkForm = { ...f, option };
  const clientErrors = p ? validateBulk(form, p) : {};
  const errors = mergeFieldErrors(clientErrors, approve.error, submitted);
  const canSubmit = p?.can_bulk === true;

  const submit = () => {
    if (!p || pending) return;
    setSubmitted(true);
    setConflict(null);
    if (Object.values(clientErrors).some(Boolean)) return;
    approve.mutate(
      {
        pattern_key: p.pattern_key,
        option,
        note: f.note.trim(),
        item_ids: bulkSelection(p, f.unchecked),
      },
      {
        onSuccess: onDone,
        onError: (e) => {
          if (isApiError(e) && e.status === 409) {
            // Something changed since the preview: say what, and show the list as it is now.
            setConflict(e.detail ?? e.title);
            approve.reset();
            void preview.refetch();
          }
        },
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
    >
      <DialogContent
        title="Approve together"
        description={`Items with the pattern of “${group.example_title}”. Each item gets its own approval record, linked to one batch, with your option and reason.`}
        size="lg"
        dismissible={!pending}
      >
        <form
          id={formId}
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <DialogBody className={s.stack}>
            {conflict ? (
              <div role="alert">
                <Callout tone="warning" title="Nothing was approved">
                  <p>{conflict}</p>
                  <p>The list below is read again. Check it, then approve again.</p>
                </Callout>
              </div>
            ) : null}
            {preview.isPending ? (
              <div className={s.stackSm} aria-busy="true">
                <span className="sr-only">Loading the items of this pattern…</span>
                <Skeleton height="6rem" />
                <Skeleton height="4rem" />
              </div>
            ) : preview.isError ? (
              <ApiErrorView
                error={preview.error}
                title="Could not load the items of this pattern"
                onRetry={() => void preview.refetch()}
                retrying={preview.isFetching}
                compact
              />
            ) : (
              <BulkBody
                preview={preview.data}
                form={form}
                errors={errors}
                disabled={pending}
                onChange={(patch) => {
                  setF((x) => ({ ...x, ...patch }));
                  if (approve.error) approve.reset();
                }}
              />
            )}
            <FormError error={approve.error} fields={FIELDS} />
          </DialogBody>
          <DialogFooter>
            <Button variant="secondary" onClick={onClose} disabled={pending}>
              {canSubmit ? 'Cancel' : 'Close'}
            </Button>
            {p?.can_bulk ? (
              <Button
                type="submit"
                variant="primary"
                loading={pending}
                disabled={preview.isFetching}
              >
                Approve {bulkSelection(p, f.unchecked).length} items
              </Button>
            ) : null}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function BulkBody({
  preview: p,
  form,
  errors,
  disabled,
  onChange,
}: {
  preview: ReviewBulkPreview;
  form: BulkForm;
  errors: Partial<Record<(typeof FIELDS)[number], string>>;
  disabled: boolean;
  onChange: (patch: Partial<BulkForm>) => void;
}) {
  const checked = bulkSelection(p, form.unchecked);
  const firstCount = (o: string) =>
    Object.values(p.first_approver_options).filter((x) => x === o).length;
  const options: Choice[] = p.options.map((o) => {
    const n = firstCount(o);
    return {
      value: o,
      label: o,
      ...(n > 0
        ? { description: `The first approver of ${String(n)} item(s) chose this option.` }
        : {}),
    };
  });
  return (
    <>
      {!p.can_bulk ? (
        <Callout tone="info" title="These items cannot be approved together">
          {p.reason ?? 'Decide them one by one.'}
        </Callout>
      ) : null}
      {p.eligible.length > 0 ? (
        <CheckboxGroup
          legend={`Items to approve (${String(checked.length)} of ${String(p.eligible.length)} checked)`}
          help={`All are checked. Uncheck any you want to decide on their own; keep at least ${String(BULK_MIN_ITEMS)}.`}
          options={p.eligible.map((i) => ({
            value: i.id,
            label: i.title,
            description: <ItemFacts item={i} first={p.first_approver_options[i.id]} />,
          }))}
          value={checked}
          onValueChange={(ids) =>
            onChange({ unchecked: p.eligible.filter((i) => !ids.includes(i.id)).map((i) => i.id) })
          }
          maxHeight="16rem"
          error={errors.item_ids}
          disabled={disabled || !p.can_bulk}
        />
      ) : null}
      <Excluded preview={p} />
      {p.can_bulk ? (
        <>
          <RadioCards
            legend="Option to approve"
            help="Only options every item above has."
            options={options}
            value={form.option}
            onValueChange={(o) => onChange({ option: o })}
            error={errors.option}
            disabled={disabled}
          />
          <Field
            label="Reason"
            help={`At least ${String(BULK_MIN_NOTE)} characters. Recorded on every item and in the audit log.`}
            error={errors.note}
            required
          >
            <Textarea
              rows={3}
              maxLength={4000}
              value={form.note}
              disabled={disabled}
              onChange={(e) => onChange({ note: e.target.value })}
            />
          </Field>
        </>
      ) : null}
    </>
  );
}

function ItemFacts({ item, first }: { item: ReviewItem; first: string | undefined }) {
  const risk = riskInfo(item.risk);
  const comp = complianceInfo(item.compliance);
  return (
    <span className={styles.bulkFacts}>
      <span>{risk.label}</span>
      <span>{comp.label}</span>
      {first !== undefined ? (
        <span>
          Needs two approvals; its first approver chose “{first}”. Approve the same option.
        </span>
      ) : null}
    </span>
  );
}

function Excluded({ preview: p }: { preview: ReviewBulkPreview }) {
  if (p.excluded.length === 0) return null;
  const critical = p.excluded.some((x) => x.item.compliance === 'critical');
  return (
    <section aria-labelledby="bulk-excluded-head" className={s.stackSm}>
      <h3 id="bulk-excluded-head" className={styles.sectionTitle}>
        Left out ({p.excluded.length})
      </h3>
      <p className={`${s.small} ${s.muted}`}>
        {critical
          ? 'Compliance-critical items are never approved together: each is decided one by one, by its named reviewer. '
          : ''}
        These items stay open; decide each on its own.
      </p>
      <ul className={styles.bulkExcluded}>
        {p.excluded.map((x) => (
          <li key={x.item.id}>
            <span className={s.cellPrimary}>{x.item.title}</span>
            <span className={`${s.small} ${s.muted}`}>{x.reason}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
