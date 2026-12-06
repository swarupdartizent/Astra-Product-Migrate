import { useState } from 'react';
import type { Project } from '@/api/types';
import { Tab, TabPanel, Tabs, TabsList } from '@/ui';
import { CandidatesView } from './CandidatesView';
import {
  AGENTIFICATION_SECTION_LABELS,
  AGENTIFICATION_SECTIONS,
  type AgentificationSection,
} from './model';
import { WorkersView } from './WorkersView';
import { WorkflowsView } from './WorkflowsView';

export interface AgentificationTabProps {
  project: Project;
  /** The section from the URL. Without it the tab keeps its own state (tests, embedding). */
  section?: AgentificationSection;
  onSection?: (section: AgentificationSection) => void;
}

/**
 * Agentification (I15): workflows rebuilt from process logs, candidates ranked for Digital
 * Workers, and the project's Digital Workers. The section lives in the URL.
 */
export function AgentificationTab({ project, section, onSection }: AgentificationTabProps) {
  const [local, setLocal] = useState<AgentificationSection>('workflows');
  const current = section ?? local;
  return (
    <Tabs
      value={current}
      onValueChange={(v) => {
        const next = v as AgentificationSection;
        if (onSection) onSection(next);
        else setLocal(next);
      }}
    >
      <TabsList aria-label="Agentification sections">
        {AGENTIFICATION_SECTIONS.map((sec) => (
          <Tab key={sec} value={sec}>
            {AGENTIFICATION_SECTION_LABELS[sec]}
          </Tab>
        ))}
      </TabsList>
      <TabPanel value="workflows">
        {current === 'workflows' ? <WorkflowsView project={project} /> : null}
      </TabPanel>
      <TabPanel value="candidates">
        {current === 'candidates' ? <CandidatesView project={project} /> : null}
      </TabPanel>
      <TabPanel value="workers">
        {current === 'workers' ? <WorkersView project={project} /> : null}
      </TabPanel>
    </Tabs>
  );
}
