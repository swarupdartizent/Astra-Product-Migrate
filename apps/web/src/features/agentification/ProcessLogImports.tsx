import { Upload } from 'lucide-react';
import { useId, useState } from 'react';
import { useProcessLogs, useUploadProcessLog } from '@/api/agentification';
import { isApiError } from '@/api/errors';
import type { SourceConnection } from '@/api/types';
import { ApiErrorView } from '@/app/ApiErrorView';
import { FormDialog } from '@/app/FormDialog';
import { Button, Callout, Mono, PlainText, Skeleton, Timestamp, toast } from '@/ui';
import s from '../shared.module.css';
import { toBase64 } from '../packs/model';
import { processLogFileError } from './model';
import styles from './Agentification.module.css';

const EXAMPLE = `{"process": "Request intake", "case": "R-1001", "activity": "Check request", "timestamp": "2026-10-01T08:15:00Z", "lifecycle": "start", "actor": "a.person", "actor_type": "human"}
{"process": "Request intake", "case": "R-1001", "activity": "Check request", "timestamp": "2026-10-01T08:21:00Z", "lifecycle": "complete", "actor": "a.person", "actor_type": "human", "data": {"amount": 120, "region": "north"}}`;

/** Process logs (workflow history, task or ticket events) imported for one source connection. */
export function ProcessLogImports({ connection }: { connection: SourceConnection }) {
  const list = useProcessLogs(connection.id);
  const [open, setOpen] = useState(false);
  const headingId = useId();
  return (
    <section aria-labelledby={headingId}>
      <div
        className={s.row}
        style={{ justifyContent: 'space-between', marginBottom: 'var(--space-2)' }}
      >
        <h3 id={headingId} className={s.cellPrimary}>
          Process logs
        </h3>
        {connection.can_manage ? (
          <Button
            size="sm"
            leadingIcon={<Upload aria-hidden="true" />}
            onClick={() => setOpen(true)}
          >
            Import process log
          </Button>
        ) : null}
      </div>
      <p className={`${s.muted} ${s.xs}`} style={{ marginBottom: 'var(--space-2)' }}>
        Workflow history, task or ticket events rebuild the real workflows of the projects that use
        this connection. Events stay in the tenant database.
      </p>
      {list.isPending ? (
        <Skeleton height="2.5rem" />
      ) : list.isError ? (
        <ApiErrorView
          error={list.error}
          title="Could not load process-log imports"
          compact
          onRetry={() => void list.refetch()}
        />
      ) : list.data.length === 0 ? (
        <p className={s.muted}>No process log imported yet.</p>
      ) : (
        <ul className={styles.plainList} aria-label={`Process-log imports for ${connection.name}`}>
          {list.data.map((i) => (
            <li key={i.id} className={s.row}>
              <Mono className={s.small}>{i.filename}</Mono>
              <span className={s.small}>
                {i.events.toLocaleString()} events, {i.cases.toLocaleString()} cases,{' '}
                {i.processes.toLocaleString()} {i.processes === 1 ? 'process' : 'processes'}
              </span>
              {i.first_at && i.last_at ? (
                <span className={`${s.muted} ${s.xs}`}>
                  <Timestamp value={i.first_at} format="absolute" /> to{' '}
                  <Timestamp value={i.last_at} format="absolute" />
                </span>
              ) : null}
              <span className={`${s.muted} ${s.xs}`}>
                imported <Timestamp value={i.created_at} />
                {i.created_by ? ` by ${i.created_by}` : ''}
              </span>
            </li>
          ))}
        </ul>
      )}
      {open ? <ImportDialog connection={connection} onClose={() => setOpen(false)} /> : null}
    </section>
  );
}

function ImportDialog({
  connection,
  onClose,
}: {
  connection: SourceConnection;
  onClose: () => void;
}) {
  const upload = useUploadProcessLog(connection.id);
  const inputId = useId();
  const errorId = useId();
  const [file, setFile] = useState<File | null>(null);
  const [reading, setReading] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const clientError = file ? processLogFileError(file) : 'Choose a file.';
  const serverError = isApiError(upload.error)
    ? (upload.error.fieldErrors.content_base64 ?? upload.error.fieldErrors.filename)
    : undefined;
  const shown = (submitted ? clientError : null) ?? serverError;
  return (
    <FormDialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title={`Import a process log for ${connection.name}`}
      submitLabel="Import"
      size="lg"
      pending={reading || upload.isPending}
      error={upload.error}
      fields={['content_base64', 'filename']}
      onSubmit={() => {
        setSubmitted(true);
        if (clientError || !file) return;
        setReading(true);
        void file
          .arrayBuffer()
          .then((buf) => {
            setReading(false);
            upload.mutate(
              { filename: file.name, content_base64: toBase64(new Uint8Array(buf)) },
              {
                onSuccess: (imp) => {
                  toast.success(
                    `Imported ${imp.events.toLocaleString()} events in ${imp.cases.toLocaleString()} cases`,
                  );
                  onClose();
                },
              },
            );
          })
          .catch(() => setReading(false));
      }}
    >
      <div className={s.stackSm}>
        <h3 className={s.cellPrimary}>The process-log format</h3>
        <p className={s.small}>
          One event per line (JSONL) or one per row of a CSV file with a header. Each event has:
        </p>
        <ul className={styles.list}>
          <li>
            <Mono>process</Mono>, <Mono>case</Mono>, <Mono>activity</Mono> and{' '}
            <Mono>timestamp</Mono> (ISO 8601): required
          </li>
          <li>
            <Mono>lifecycle</Mono>: <Mono>start</Mono> or <Mono>complete</Mono> (the default). Work
            time needs start events; without them it is shown as not measured.
          </li>
          <li>
            <Mono>actor</Mono>, <Mono>actor_type</Mono> (<Mono>human</Mono> or <Mono>system</Mono>)
            and <Mono>outcome</Mono>: optional
          </li>
          <li>
            <Mono>data</Mono>: the fields the step used. In CSV, one <Mono>data.field</Mono> column
            per field.
          </li>
        </ul>
        <PlainText label="Example JSONL events">{EXAMPLE}</PlainText>
        <p className={`${s.muted} ${s.xs}`}>
          Up to 25 MB and 1,000,000 events per file; split larger logs.
        </p>
      </div>
      <div className={s.stackSm}>
        <label htmlFor={inputId} className={s.cellPrimary}>
          File (.jsonl or .csv) <span aria-hidden="true">*</span>
        </label>
        <input
          id={inputId}
          type="file"
          accept=".jsonl,.ndjson,.json,.csv"
          required
          aria-invalid={shown ? true : undefined}
          aria-describedby={shown ? errorId : undefined}
          className={styles.fileInput}
          onChange={(e) => {
            setFile(e.target.files?.[0] ?? null);
            if (upload.error) upload.reset();
          }}
        />
        {file ? (
          <span className={`${s.muted} ${s.xs}`}>
            {file.name}, {(file.size / 1024).toFixed(1)} KB
          </span>
        ) : null}
        {shown ? (
          <Callout tone="danger" live>
            <span id={errorId}>{shown}</span>
          </Callout>
        ) : null}
      </div>
    </FormDialog>
  );
}
