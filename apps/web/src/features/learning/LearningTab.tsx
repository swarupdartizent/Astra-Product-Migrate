import { useState } from 'react';
import type { Project } from '@/api/types';
import { Tab, TabPanel, Tabs, TabsList } from '@/ui';
import { DecisionModelView } from './DecisionModelView';
import { LEARNING_SECTION_LABELS, LEARNING_SECTIONS, type LearningSection } from './model';
import { ProposalsView } from './ProposalsView';
import { SkillsView } from './SkillsView';

export interface LearningTabProps {
  project: Project;
  /** The section from the URL. Without it the tab keeps its own state (tests, embedding). */
  section?: LearningSection;
  onSection?: (section: LearningSection) => void;
}

/**
 * Learning (I16): the project's skills, the decision model and ontology proposals. The section
 * lives in the URL.
 */
export function LearningTab({ project, section, onSection }: LearningTabProps) {
  const [local, setLocal] = useState<LearningSection>('skills');
  const current = section ?? local;
  return (
    <Tabs
      value={current}
      onValueChange={(v) => {
        const next = v as LearningSection;
        if (onSection) onSection(next);
        else setLocal(next);
      }}
    >
      <TabsList aria-label="Learning sections">
        {LEARNING_SECTIONS.map((sec) => (
          <Tab key={sec} value={sec}>
            {LEARNING_SECTION_LABELS[sec]}
          </Tab>
        ))}
      </TabsList>
      <TabPanel value="skills">
        {current === 'skills' ? <SkillsView project={project} /> : null}
      </TabPanel>
      <TabPanel value="decisions">
        {current === 'decisions' ? <DecisionModelView project={project} /> : null}
      </TabPanel>
      <TabPanel value="proposals">
        {current === 'proposals' ? <ProposalsView project={project} /> : null}
      </TabPanel>
    </Tabs>
  );
}
