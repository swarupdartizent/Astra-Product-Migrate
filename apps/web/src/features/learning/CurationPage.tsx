import { RequirePermission } from '@/app/RequirePermission';
import { usePermissions } from '@/app/permissions';
import { useDocumentTitle } from '@/lib/useDocumentTitle';
import { PageHeader, Tab, TabPanel, Tabs, TabsList } from '@/ui';
import { MemoryBatchesView } from './MemoryBatchesView';
import {
  CURATION_PERMISSIONS,
  CURATION_SECTION_LABELS,
  CURATION_SECTIONS,
  type CurationSearch,
  type CurationSection,
} from './model';
import { ProposalQueueView } from './ProposalQueueView';
import { SharedMemoryView } from './SharedMemoryView';

const NEEDS: Record<CurationSection, string> = {
  proposals: 'ontology:curate',
  batches: 'memory:curate',
  shared: 'memory:curate',
};

export interface CurationPageProps {
  search: CurationSearch;
  onSearch: (next: CurationSearch, replace: boolean) => void;
}

/**
 * Curation (I16): the ontology proposal queue, shared-memory batches per customer, and shared
 * memory. For ontology and pack curators on the platform.
 */
export function CurationPage(props: CurationPageProps) {
  useDocumentTitle('Curation');
  return (
    <RequirePermission permission={CURATION_PERMISSIONS}>
      <CurationView {...props} />
    </RequirePermission>
  );
}

function CurationView({ search, onSearch }: CurationPageProps) {
  const { can } = usePermissions();
  const visible = CURATION_SECTIONS.filter((sec) => can(NEEDS[sec]));
  const current =
    search.section && visible.includes(search.section)
      ? search.section
      : (visible[0] ?? 'proposals');
  return (
    <>
      <PageHeader
        title="Curation"
        description="Decide changes proposed to domain packs, and check what customers' decisions may teach other customers."
      />
      <Tabs
        value={current}
        onValueChange={(v) => onSearch({ section: v as CurationSection }, true)}
      >
        <TabsList aria-label="Curation sections">
          {visible.map((sec) => (
            <Tab key={sec} value={sec}>
              {CURATION_SECTION_LABELS[sec]}
            </Tab>
          ))}
        </TabsList>
        {visible.includes('proposals') ? (
          <TabPanel value="proposals">
            <ProposalQueueView
              status={search.status ?? 'open'}
              onStatus={(status) => onSearch({ section: 'proposals', status }, true)}
            />
          </TabPanel>
        ) : null}
        {visible.includes('batches') ? (
          <TabPanel value="batches">
            <MemoryBatchesView
              tenantId={search.tenant ?? null}
              batchId={search.batch ?? null}
              onSelect={(next) =>
                onSearch(
                  {
                    section: 'batches',
                    ...(next.tenant ? { tenant: next.tenant } : {}),
                    ...(next.batch ? { batch: next.batch } : {}),
                  },
                  false,
                )
              }
            />
          </TabPanel>
        ) : null}
        {visible.includes('shared') ? (
          <TabPanel value="shared">
            <SharedMemoryView
              subject={search.subject ?? null}
              onSubject={(subject) =>
                onSearch({ section: 'shared', ...(subject ? { subject } : {}) }, true)
              }
            />
          </TabPanel>
        ) : null}
      </Tabs>
    </>
  );
}
