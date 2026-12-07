import { Lightbulb, Sparkles } from 'lucide-react';
import { useState } from 'react';
import { useDecideSkill, useDraftSkills, useSkills } from '@/api/learning';
import type { CorrectionEvidence, ErrorEvidence, Skill } from '@/api/learning-types';
import type { Project } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { mergeFieldErrors } from '@/lib/forms';
import { FormDialog } from '@/app/FormDialog';
import { FormError } from '@/app/FormError';
import {
  Badge,
  Button,
  Callout,
  EmptyState,
  Field,
  SegmentedControl,
  Skeleton,
  StatusPill,
  Textarea,
  Timestamp,
  toast,
} from '@/ui';
import s from '../shared.module.css';
import { noteError, SKILL_STATUSES, skillStatus } from './model';
import styles from './Learning.module.css';

type Filter = (typeof SKILL_STATUSES)[number] | 'all';
type Action = 'approve' | 'reject' | 'retire';

/**
 * Project skills (E21.F2.S1): advice drafted from repeated corrections and refused tool requests.
 * Agents use a skill only after a person approves it, and a skill never changes an agent's rules.
 */
export function SkillsView({ project }: { project: Project }) {
  const q = useSkills(project.id);
  const canApprove = project.permissions.includes('skill:approve');
  const draft = useDraftSkills(project.id);
  const [filter, setFilter] = useState<Filter>('draft');
  const [deciding, setDeciding] = useState<{ skill: Skill; action: Action } | null>(null);

  if (q.isPending) return <Skeleton height="12rem" />;
  if (q.isError) {
    return (
      <ApiErrorView
        error={q.error}
        title="Could not load the project's skills"
        onRetry={() => void q.refetch()}
        retrying={q.isFetching}
      />
    );
  }
  const { skills, min_repeats: minRepeats } = q.data;
  const count = (st: string) => skills.filter((k) => k.status === st).length;
  const shown = filter === 'all' ? skills : skills.filter((k) => k.status === filter);

  return (
    <div className={s.stack}>
      <Callout tone="info" title="Agents use approved skills only">
        A skill is advice added to an agent&apos;s instructions under a heading that says it never
        changes the agent&apos;s rules. Tools, guardrails, limits and approvals always come from the
        agent&apos;s manifest. Skills are drafted when the same correction, or the same refused tool
        request, happens at least {minRepeats} times.
      </Callout>
      <div className={s.row} style={{ justifyContent: 'space-between' }}>
        <SegmentedControl<Filter>
          label="Show skills"
          options={[
            ...SKILL_STATUSES.map((st) => ({
              value: st,
              label: `${skillStatus(st).label} (${String(count(st))})`,
            })),
            { value: 'all', label: `All (${String(skills.length)})` },
          ]}
          value={filter}
          onValueChange={setFilter}
        />
        {canApprove ? (
          <Button
            leadingIcon={<Sparkles aria-hidden="true" />}
            loading={draft.isPending}
            onClick={() =>
              draft.mutate(undefined, {
                onSuccess: (out) => {
                  if (out.drafted.length === 0) {
                    toast.info('No new skills to draft', {
                      description: `No new correction or refused tool request has repeated ${String(minRepeats)} times.`,
                    });
                  } else {
                    toast.success(
                      `${String(out.drafted.length)} skill${out.drafted.length === 1 ? '' : 's'} drafted`,
                      { description: 'Review each draft. Agents use it only after approval.' },
                    );
                    setFilter('draft');
                  }
                },
              })
            }
          >
            Draft skills from evidence
          </Button>
        ) : null}
      </div>
      {draft.error ? <FormError error={draft.error} /> : null}
      {shown.length === 0 ? (
        <EmptyState
          icon={<Lightbulb />}
          title={
            filter === 'all'
              ? 'No skills yet'
              : `No ${skillStatus(filter).label.toLowerCase()} skills`
          }
          body={
            canApprove
              ? 'Use "Draft skills from evidence" to look for repeated corrections and refused tool requests.'
              : 'A data SME or migration lead drafts skills from repeated corrections and refused tool requests.'
          }
        />
      ) : (
        <ul className={styles.plainList} aria-label="Skills">
          {shown.map((k) => (
            <li key={k.id}>
              <SkillCard
                skill={k}
                {...(canApprove
                  ? { onDecide: (action: Action) => setDeciding({ skill: k, action }) }
                  : {})}
              />
            </li>
          ))}
        </ul>
      )}
      {deciding ? (
        <DecideSkillDialog
          project={project}
          skill={deciding.skill}
          action={deciding.action}
          onClose={() => setDeciding(null)}
        />
      ) : null}
    </div>
  );
}

function isCorrection(k: Skill, e: unknown): e is CorrectionEvidence {
  return k.origin === 'corrections' && typeof e === 'object' && e !== null && 'chosen' in e;
}

function isError(k: Skill, e: unknown): e is ErrorEvidence {
  return k.origin === 'errors' && typeof e === 'object' && e !== null && 'tool' in e;
}

function SkillCard({ skill: k, onDecide }: { skill: Skill; onDecide?: (a: Action) => void }) {
  const st = skillStatus(k.status);
  const id = `skill-${k.id}`;
  const ev = k.evidence;
  return (
    <article className={styles.item} aria-labelledby={id}>
      <div className={styles.itemHead}>
        <h3 id={id} className={styles.itemTitle}>
          {k.title}
        </h3>
        <span className={s.badges}>
          <StatusPill tone={st.tone}>{st.label}</StatusPill>
          <Badge>{k.agent_name ? `Agent: ${k.agent_name}` : 'Every agent'}</Badge>
        </span>
      </div>
      <p className={styles.advice}>{k.text}</p>
      <details className={styles.details}>
        <summary className={styles.summary}>
          Evidence:{' '}
          {k.origin === 'corrections'
            ? 'repeated corrections'
            : k.origin === 'errors'
              ? 'refused tool requests'
              : k.origin}
        </summary>
        {isCorrection(k, ev) ? (
          <dl className={styles.facts}>
            <dt>Kind of question</dt>
            <dd>{ev.subject_type.replace(/_/g, ' ')}</dd>
            <dt>Example</dt>
            <dd>{ev.example}</dd>
            <dt>Suggested</dt>
            <dd>{ev.suggested}</dd>
            <dt>People chose</dt>
            <dd>
              {ev.chosen}, {ev.times} times
            </dd>
            <dt>Review items</dt>
            <dd>{ev.items.length}</dd>
          </dl>
        ) : isError(k, ev) ? (
          <dl className={styles.facts}>
            <dt>Agent</dt>
            <dd>{ev.agent}</dd>
            <dt>Refused tool</dt>
            <dd>{ev.tool}</dd>
            <dt>Times refused</dt>
            <dd>{ev.times}</dd>
          </dl>
        ) : (
          <pre className={styles.yaml}>{JSON.stringify(ev, null, 2)}</pre>
        )}
      </details>
      <p className={`${s.xs} ${s.muted}`}>
        Drafted <Timestamp value={k.created_at} />
        {k.decided_at ? (
          <>
            {' '}
            · {st.label} by {k.decided_by ?? 'unknown person'} <Timestamp value={k.decided_at} />
            {k.decision_note ? `: ${k.decision_note}` : ''}
          </>
        ) : null}
      </p>
      {onDecide && (k.status === 'draft' || k.status === 'approved') ? (
        <div className={s.row}>
          {k.status === 'draft' ? (
            <>
              <Button variant="primary" size="sm" onClick={() => onDecide('approve')}>
                Approve…
              </Button>
              <Button variant="secondary" size="sm" onClick={() => onDecide('reject')}>
                Reject…
              </Button>
            </>
          ) : (
            <Button variant="secondary" size="sm" onClick={() => onDecide('retire')}>
              Retire…
            </Button>
          )}
        </div>
      ) : null}
    </article>
  );
}

const ACTION_TEXT: Record<Action, { title: string; submit: string; help: string }> = {
  approve: {
    title: 'Approve the skill',
    submit: 'Approve',
    help: 'Agents start using it on their next run. You may edit the advice first.',
  },
  reject: { title: 'Reject the skill', submit: 'Reject', help: 'Agents never use it.' },
  retire: {
    title: 'Retire the skill',
    submit: 'Retire',
    help: 'Agents stop using it on their next run.',
  },
};

const DONE: Record<Action, string> = {
  approve: 'Skill approved. Agents use it from their next run.',
  reject: 'Skill rejected',
  retire: 'Skill retired. Agents stop using it from their next run.',
};

function DecideSkillDialog({
  project,
  skill,
  action,
  onClose,
}: {
  project: Project;
  skill: Skill;
  action: Action;
  onClose: () => void;
}) {
  const decide = useDecideSkill(project.id);
  const [text, setText] = useState(skill.text);
  const [note, setNote] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const noteErr = noteError(note);
  const textErr =
    action === 'approve' && !text.trim()
      ? 'The advice cannot be empty.'
      : text.length > 4000
        ? 'Keep the advice to 4,000 characters.'
        : undefined;
  const errors = mergeFieldErrors({ note: noteErr, text: textErr }, decide.error, submitted);
  const words = ACTION_TEXT[action];
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title={words.title}
      description={`${skill.title}. ${words.help}`}
      submitLabel={words.submit}
      tone={action === 'approve' ? 'default' : 'danger'}
      size={action === 'approve' ? 'lg' : 'md'}
      pending={decide.isPending}
      error={null}
      onSubmit={() => {
        setSubmitted(true);
        if (noteErr || textErr) return;
        const edited = action === 'approve' && text !== skill.text ? { text } : {};
        decide.mutate(
          { id: skill.id, body: { action, note: note.trim(), ...edited } },
          {
            onSuccess: () => {
              toast.success(DONE[action]);
              onClose();
            },
          },
        );
      }}
    >
      {action === 'approve' ? (
        <Field
          label="Advice the agents receive"
          help="Advice only. Text that tries to change guardrails, tools, limits, approvals or compliance rules is refused."
          error={errors.text}
          required
        >
          <Textarea
            rows={6}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              if (decide.error) decide.reset();
            }}
            maxLength={4000}
          />
        </Field>
      ) : null}
      {/* The server's refusal sits right under the advice it refers to. */}
      <FormError error={decide.error} fields={['note', 'text']} />
      <Field
        label="Note"
        help="Why you decided this. Recorded with the decision."
        error={errors.note}
        required
      >
        <Textarea
          rows={3}
          value={note}
          onChange={(e) => {
            setNote(e.target.value);
            if (decide.error) decide.reset();
          }}
          maxLength={2000}
        />
      </Field>
    </FormDialog>
  );
}
