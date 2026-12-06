import { useProject } from '@/api/blueprints';
import { useWorker } from '@/api/agentification';
import type { WorkerDetail } from '@/api/agentification-types';
import type { Project } from '@/api/types';
import type { Breadcrumb } from '@/ui';
import { ApiErrorView } from '@/app/ApiErrorView';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import {
  Badge,
  KeyValueList,
  PageHeader,
  Skeleton,
  StatusPill,
  Tab,
  TabPanel,
  Tabs,
  TabsList,
  Timestamp,
} from '@/ui';
import s from '../shared.module.css';
import { DesignView } from './DesignView';
import {
  levelLabel,
  WORKER_TAB_LABELS,
  WORKER_TABS,
  workerStatus,
  type WorkerSearch,
  type WorkerTab,
} from './model';
import { ProductionView } from './ProductionView';
import { TestRangeView } from './TestRangeView';

export interface WorkerPageProps {
  workerId: string;
  search: WorkerSearch;
  onSearch: (next: WorkerSearch, replace: boolean) => void;
}

/**
 * A Digital Worker (E20): its design, the test range that certifies it, and production, where it
 * is released, monitored and rolled back. Actions follow the caller's permissions on the project.
 */
export function WorkerPage({ workerId, search, onSearch }: WorkerPageProps) {
  const worker = useWorker(workerId);
  useDocumentTitle(worker.data ? worker.data.name : 'Digital Worker');
  if (worker.isPending) {
    return (
      <div aria-busy="true">
        <span className="sr-only">Loading the Digital Worker…</span>
        <PageHeader
          breadcrumbs={[{ label: 'Tenants', to: '/tenants' }, { label: 'Digital Worker' }]}
          title={<Skeleton width="16rem" height="1.75rem" />}
        />
        <Skeleton height="16rem" />
      </div>
    );
  }
  if (worker.isError) {
    return (
      <>
        <PageHeader
          breadcrumbs={[{ label: 'Tenants', to: '/tenants' }, { label: 'Digital Worker' }]}
          title="Digital Worker"
        />
        <ApiErrorView
          error={worker.error}
          title="Could not load this Digital Worker"
          onRetry={() => void worker.refetch()}
          retrying={worker.isFetching}
        />
      </>
    );
  }
  return <WorkerWorkspace worker={worker.data} search={search} onSearch={onSearch} />;
}

function WorkerWorkspace({
  worker: w,
  search,
  onSearch,
}: {
  worker: WorkerDetail;
  search: WorkerSearch;
  onSearch: (next: WorkerSearch, replace: boolean) => void;
}) {
  const project = useProject(w.project_id);
  const st = workerStatus(w.status);
  const tab: WorkerTab = search.tab ?? 'design';
  const p: Project | undefined = project.data;
  return (
    <>
      <PageHeader
        breadcrumbs={[
          { label: 'Tenants', to: '/tenants' },
          ...(p
            ? ([
                {
                  label: p.tenant_name,
                  to: '/tenants/$tenantId',
                  params: { tenantId: p.tenant_id },
                },
                { label: p.name, to: '/projects/$projectId', params: { projectId: p.id } },
              ] satisfies Breadcrumb[])
            : []),
          { label: w.name },
        ]}
        title={w.name}
        meta={<StatusPill tone={st.tone}>{st.label}</StatusPill>}
        description={
          <span className={s.cellStack}>
            <span>Digital Worker for the workflow {w.process}.</span>
            {w.open_alerts > 0 ? (
              <span>
                <Badge tone="danger">
                  {w.open_alerts} open alert{w.open_alerts === 1 ? '' : 's'}
                </Badge>
              </span>
            ) : null}
          </span>
        }
      />
      <KeyValueList
        items={[
          {
            key: 'owner',
            label: 'Owner',
            value: w.owner.name ? `${w.owner.name} (receives alerts)` : null,
          },
          {
            key: 'level',
            label: 'Autonomy level',
            value:
              w.autonomy_level === null ? 'Not released' : levelLabel(w.levels, w.autonomy_level),
          },
          {
            key: 'confirmed',
            label: 'Confirmed by the worker',
            value:
              w.confirmed_level === null ? (
                'Not yet'
              ) : (
                <>
                  Level {w.confirmed_level}
                  {w.confirmed_at ? (
                    <>
                      , <Timestamp value={w.confirmed_at} />
                    </>
                  ) : null}
                </>
              ),
          },
          {
            key: 'cert',
            label: 'Certificate',
            value: w.certificate
              ? `Up to level ${String(w.certificate.max_level)}`
              : 'None for the approved design and current scenarios',
          },
        ]}
      />
      {project.isError ? (
        <ApiErrorView
          error={project.error}
          title="Could not load the project, so the actions you can take are not known"
          compact
          onRetry={() => void project.refetch()}
        />
      ) : null}
      <Tabs value={tab} onValueChange={(v) => onSearch({ tab: v as WorkerTab }, true)}>
        <TabsList aria-label="Digital Worker sections">
          {WORKER_TABS.map((t) => (
            <Tab key={t} value={t}>
              {WORKER_TAB_LABELS[t]}
            </Tab>
          ))}
        </TabsList>
        <TabPanel value="design">
          {tab === 'design' ? <DesignView worker={w} permissions={p?.permissions ?? []} /> : null}
        </TabPanel>
        <TabPanel value="test">
          {tab === 'test' ? (
            <TestRangeView
              worker={w}
              permissions={p?.permissions ?? []}
              run={search.run ?? null}
              onRun={(run) => onSearch({ tab: 'test', ...(run ? { run } : {}) }, false)}
            />
          ) : null}
        </TabPanel>
        <TabPanel value="production">
          {tab === 'production' ? (
            <ProductionView worker={w} permissions={p?.permissions ?? []} />
          ) : null}
        </TabPanel>
      </Tabs>
    </>
  );
}
