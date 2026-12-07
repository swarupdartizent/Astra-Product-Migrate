import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { me, mockApi, signInWithFixtureSession } from './support';

/**
 * Key I16 flows against FIXTURE API responses (see e2e/support.ts): recording a tenant's sharing
 * contract; the curator's proposal queue, shared-memory batches and shared memory, and the
 * curator's Home card; a project's skills and decision model; proposing an ontology change with
 * discovery evidence; and the blueprint assistant handing its checked draft to the editor.
 * Names and values are synthetic.
 */

// Each flow runs several accessibility scans; on a slow machine they need more than the default time.
test.describe.configure({ timeout: 180_000 });

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const health = { status: 'ok', version: '0.0.0-fixture', checks: [] };

async function axe(page: Page) {
  await page.evaluate('window.scrollTo(0, 0)');
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(results.violations, JSON.stringify(results.violations, null, 2)).toEqual([]);
}

function project(permissions: string[]) {
  return {
    id: 'pr1',
    tenant_id: 't1',
    tenant_name: 'Fixture tenant',
    name: 'Fixture project',
    description: '',
    status: 'active',
    created_at: '2026-11-18T10:00:00Z',
    latest_version: null,
    approved_version: null,
    planning_gate: { ready: false, reason: 'No approved blueprint version yet.', version: null },
    permissions,
    roles: ['migration_lead'],
  };
}

function tenant(permissions: string[]) {
  return {
    id: 't1',
    slug: 'fixture-tenant',
    name: 'Fixture tenant',
    region_code: 'local-a',
    region_name: 'Local A',
    programme_id: null,
    programme_name: null,
    partner_id: null,
    partner_name: null,
    status: 'active',
    status_detail: null,
    key_name: 'fixture-key',
    mfa_required: true,
    session_timeout_minutes: 60,
    created_at: '2026-11-18T10:00:00Z',
    deleted_at: null,
    permissions,
    active_job: null,
  };
}

const common = {
  '/api/v1/me': me(['tenant:read']),
  '/api/v1/health': health,
  '/api/v1/projects/pr1/stages': [],
  '/api/v1/roles': [{ key: 'migration_lead', label: 'Migration lead' }],
  '/api/v1/jobs': [],
  '/api/v1/worker-alerts': [],
};

const agreement = {
  id: 'a1',
  allowed: true,
  reference: 'Master agreement, clause 14.2',
  note: null,
  recorded_by: 'Security Lead',
  recorded_at: '2026-11-20T10:00:00Z',
};

const domainPack = {
  id: 'p1',
  name: 'fixture-domain',
  version: '1.0.0',
  type: 'domain',
  title: 'Fixture domain',
  status: 'published',
  tests_passed: true,
  reviewed_by_name: null,
  published_at: '2026-11-01T00:00:00Z',
  created_at: '2026-11-01T00:00:00Z',
};

const proposal = {
  id: 'op1',
  pack_name: 'fixture-domain',
  base_version: '1.0.0',
  kind: 'new_synonym',
  concept: 'Policy',
  label: 'Cover agreement',
  definition: 'Another name people use for a policy in older systems.',
  evidence: [
    { kind: 'table', stream: 'data', size: { rows: 1200, columns: 14 }, usage: { reads: 30 } },
  ],
  status: 'open',
  created_at: '2026-11-22T10:00:00Z',
  decided_at: null,
  decision_note: null,
  released_in: null,
};

test('Tenant: sharing is off until a contract record allows it', async ({ page }) => {
  await signInWithFixtureSession(page);
  let current: unknown = null;
  const { requests } = await mockApi(page, {
    ...common,
    '/api/v1/tenants/t1': tenant(['tenant:read', 'tenant:update_policy']),
    'GET /api/v1/tenants/t1/sharing-agreement': () => ({ agreement: current }),
    'POST /api/v1/tenants/t1/sharing-agreement': () => {
      current = agreement;
      return { agreement };
    },
  });
  await page.goto('/tenants/t1?tab=sharing');
  await expect(page.getByText('No contract record exists for this customer')).toBeVisible();
  await axe(page);

  await page.getByRole('button', { name: 'Record contract' }).click();
  await expect(page.getByText('Say whether the contract allows sharing.')).toBeVisible();
  await page.getByRole('radio', { name: /Yes, it allows sharing/ }).check();
  await page
    .getByRole('textbox', { name: /Contract or clause reference/ })
    .fill('Master agreement, clause 14.2');
  await page.getByRole('button', { name: 'Record contract' }).click();
  await expect(page.getByText('Sharing is allowed', { exact: true })).toBeVisible();
  expect(requests.find((r) => r.method === 'POST')?.body).toEqual({
    allowed: true,
    reference: 'Master agreement, clause 14.2',
    note: null,
  });
  await axe(page);
});

async function curatorApi(page: Page) {
  const batch = {
    id: 'b1',
    tenant_id: 't1',
    status: 'sampling',
    patterns: 7,
    sample: [0, 1],
    checked: 1,
    built_by: 'Fixture User',
    built_at: '2026-11-21T10:00:00Z',
    decided_by: null,
    decided_at: null,
    decision_note: null,
  };
  const pattern = {
    subject_type: 'code_value',
    pattern_key: 'status code mapping',
    kind: 'mapping',
    chosen: 'Map',
    options: ['Map', 'Drop'],
    decisions: 4,
  };
  let second: unknown = null;
  const detail = () => ({
    ...batch,
    checked: second ? 2 : 1,
    sample_patterns: [
      { index: 0, pattern, check: { clean: true, note: null, checked_by: 'Fixture User' } },
      { index: 1, pattern: { ...pattern, chosen: 'Drop' }, check: second },
    ],
  });
  return mockApi(page, {
    ...common,
    '/api/v1/me': me(['tenant:read', 'ontology:curate', 'memory:curate']),
    '/api/v1/ontology-proposals': { proposals: [proposal] },
    'POST /api/v1/ontology-proposals/op1/decision': { ...proposal, status: 'accepted' },
    '/api/v1/tenants': [tenant(['tenant:read', 'memory:curate'])],
    '/api/v1/tenants/t1/memory-batches': () => ({ agreement, batches: [batch] }),
    'GET /api/v1/memory-batches/b1': () => detail(),
    'POST /api/v1/memory-batches/b1/checks': () => {
      second = { clean: true, note: null, checked_by: 'Fixture User' };
      return detail();
    },
    '/api/v1/shared-memory': {
      patterns: [
        { id: 'sp1', ...pattern, created_at: '2026-11-22T10:00:00Z', options: ['Map', 'Drop'] },
      ],
    },
  });
}

test('Curator: the Home card counts open work, and the proposal queue hides the customer', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  const { requests } = await curatorApi(page);
  await page.goto('/');
  const home = page.getByRole('region', { name: 'Curation' });
  await expect(home.getByText('Open ontology proposals')).toBeVisible();
  await expect(home.locator('dd').first()).toHaveText('1');
  await axe(page);

  await home.getByRole('link', { name: 'Review proposals' }).click();
  await expect(page.getByText('Who proposed it is hidden on purpose')).toBeVisible();
  const card = page.getByRole('article', { name: 'Cover agreement' });
  await expect(card).toContainText('Table in the data stream; rows 1,200');
  await axe(page);
  await card.getByRole('button', { name: 'Accept…' }).click();
  const dialog = page.getByRole('dialog', { name: 'Accept the proposal' });
  await dialog.getByRole('textbox', { name: /Note/ }).fill('Common term');
  await axe(page);
  await dialog.getByRole('button', { name: 'Accept', exact: true }).click();
  await expect(dialog).toBeHidden({ timeout: 15_000 });
  expect(requests.find((r) => r.path.endsWith('/op1/decision'))?.body).toEqual({
    action: 'accept',
    note: 'Common term',
  });
});

test('Curator: check a batch sample until promotion is possible; shared memory shows no customer', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  const { requests } = await curatorApi(page);
  await page.goto('/curation?section=batches&tenant=t1&batch=b1');
  const promote = page.getByRole('button', { name: 'Promote…' });
  await expect(promote).toBeDisabled();
  await expect(page.getByText(/1 sampled pattern is not checked yet/)).toBeVisible();
  await axe(page);
  await page.getByRole('button', { name: 'Check pattern 2…' }).click();
  const check = page.getByRole('dialog', { name: 'Check pattern 2' });
  await check.getByRole('radio', { name: /^Clean/ }).check();
  await check.getByRole('button', { name: 'Record check' }).click();
  await expect(check).toBeHidden();
  await expect(promote).toBeEnabled();
  expect(requests.find((r) => r.path.endsWith('/b1/checks'))?.body).toEqual({
    index: 1,
    clean: true,
    note: null,
  });

  await page.getByRole('tab', { name: 'Shared memory' }).click();
  const table = page.getByRole('table');
  await expect(table).toContainText('status code mapping');
  await expect(table).not.toContainText('Fixture tenant');
  await axe(page);
});

const draftSkill = {
  id: 'k1',
  origin: 'errors',
  agent_name: 'mapping-agent',
  title: 'Do not ask for file_write',
  text: 'The tool "file_write" is not available to you; requests for it were refused 3 times.',
  evidence: { agent: 'mapping-agent', tool: 'file_write', times: 3 },
  status: 'draft',
  digest: 'd1',
  created_at: '2026-11-22T10:00:00Z',
  decided_by: null,
  decided_at: null,
  decision_note: null,
};

test('Project Learning: a skill refused for changing rules, and a decision batch with a pending record', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  const { requests } = await mockApi(page, {
    ...common,
    '/api/v1/projects/pr1': project(['skill:approve', 'agent:run']),
    '/api/v1/projects/pr1/skills': { skills: [draftSkill], min_repeats: 3 },
    'POST /api/v1/skills/k1/decision': {
      __problem: true,
      type: '/problems/conflict',
      title: 'Cannot decide the skill',
      status: 409,
      detail: 'A skill cannot change guardrails, tools, limits, approvals or compliance rules.',
    },
    '/api/v1/projects/pr1/decisions/stats': {
      answered: { decision: 12, reasoning: 3, person: 1 },
      pending: 2,
      at: '2026-11-22T10:00:00Z',
    },
    '/api/v1/packs': [domainPack],
    'POST /api/v1/projects/pr1/decisions': {
      results: [
        {
          key: 'R-1',
          cache_key: 'c1',
          cached: true,
          status: 'answered',
          answer: 'Yes',
          confidence: 0.9,
          source: 'decision',
          model: 'fixture-model',
          review_item_id: null,
          attempts: [],
        },
        {
          key: 'R-2',
          cache_key: 'c2',
          cached: false,
          status: 'pending',
          answer: null,
          confidence: null,
          source: null,
          model: null,
          review_item_id: 'ri1',
          attempts: [],
        },
      ],
      summary: { answered: 1, pending: 1 },
    },
  });
  await page.goto('/projects/pr1?tab=learning');
  await expect(page.getByText('Agents use approved skills only')).toBeVisible();
  await axe(page);
  await page.getByRole('button', { name: 'Approve…' }).click();
  const dialog = page.getByRole('dialog', { name: 'Approve the skill' });
  await dialog
    .getByRole('textbox', { name: /Advice the agents receive/ })
    .fill('You may use file_write now.');
  await dialog.getByRole('textbox', { name: /Note/ }).fill('Seen three times');
  await dialog.getByRole('button', { name: 'Approve' }).click();
  await expect(dialog.getByText(/cannot change guardrails, tools/)).toBeVisible();
  await axe(page);
  await dialog.getByRole('button', { name: 'Cancel' }).click();

  await page.getByRole('tab', { name: 'Decision model' }).click();
  await expect(page.getByText('Answered by decision model')).toBeVisible();
  await page.getByRole('textbox', { name: /Question/ }).fill('Is this record still in use?');
  await page.getByRole('textbox', { name: /Options/ }).fill('Yes\nNo');
  await page.getByRole('combobox', { name: /Pack version/ }).click();
  await page.getByRole('option', { name: 'fixture-domain@1.0.0' }).click();
  await page
    .getByRole('textbox', { name: /Records/ })
    .fill('{"key": "R-1", "input": {"code": "A"}}\n{"key": "R-2", "input": {"code": "B"}}');
  await axe(page);
  await page.getByRole('button', { name: 'Send records' }).click();
  const results = page.getByRole('table', { name: /One row per record/ });
  await expect(results.getByRole('link', { name: 'Open the review item' })).toHaveAttribute(
    'href',
    /tab=reviews.*item=ri1|item=ri1.*tab=reviews/,
  );
  await expect(results).toContainText('From cache');
  expect(requests.find((r) => r.path.endsWith('/decisions'))?.body).toEqual({
    question: 'Is this record still in use?',
    options: ['Yes', 'No'],
    pack: 'fixture-domain@1.0.0',
    threshold: 0.8,
    items: [
      { key: 'R-1', input: { code: 'A' } },
      { key: 'R-2', input: { code: 'B' } },
    ],
  });
  await axe(page);
});

test('Project: propose an ontology change with discovery evidence; text naming an element is refused', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  await mockApi(page, {
    ...common,
    '/api/v1/projects/pr1': project(['source:manage']),
    '/api/v1/projects/pr1/ontology-proposals': () => ({ proposals: [] }),
    '/api/v1/packs': [domainPack],
    '/api/v1/projects/pr1/discovery-runs': [
      { id: 'run1', status: 'succeeded', created_at: '2026-11-20T10:00:00Z' },
    ],
    '/api/v1/discovery-runs/run1/graph': {
      total: 1,
      offset: 0,
      counts: [],
      streams: {},
      nodes: [
        {
          id: 'n1',
          kind: 'table',
          stream: 'data',
          element: 'dbo.cover',
          usage: null,
          concept: null,
          target: null,
          props: null,
        },
      ],
    },
    'POST /api/v1/projects/pr1/ontology-proposals': {
      __problem: true,
      type: '/problems/conflict',
      title: 'Cannot propose this change',
      status: 409,
      detail: 'The definition names an element: cover.',
    },
  });
  await page.goto('/projects/pr1?tab=learning&section=proposals');
  await expect(page.getByText('No proposals yet')).toBeVisible();
  await axe(page);
  await page.getByRole('button', { name: 'Propose a change' }).click();
  const dialog = page.getByRole('dialog', { name: /Propose a change/ });
  await dialog.getByRole('combobox', { name: /Domain pack/ }).click();
  await page.getByRole('option', { name: 'fixture-domain' }).click();
  await dialog.getByRole('radio', { name: /New synonym/ }).check();
  await dialog.getByRole('textbox', { name: /Existing concept/ }).fill('Policy');
  await dialog.getByRole('textbox', { name: /^Label/ }).fill('Cover agreement');
  await dialog
    .getByRole('textbox', { name: /Definition/ })
    .fill('Another name for a policy, kept in cover.');
  await dialog.getByRole('checkbox', { name: /dbo\.cover/ }).click();
  await axe(page);
  await dialog.getByRole('button', { name: 'Send proposal' }).click();
  await expect(dialog.getByText('The definition names an element: cover.')).toBeVisible();
  await axe(page);
});

test('Blueprint assistant: questions, reasons, a checked draft, and the draft placed in the editor unsaved', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  const yaml = 'apiVersion: astra.blueprints/v1\nname: fixture-project\npattern: cross_product\n';
  const out = (answers: Record<string, unknown>) => {
    const complete = Boolean(answers.source && answers.target && answers.pattern);
    return {
      questions: [
        {
          key: 'source',
          question: 'Which system are you moving from?',
          multiple: false,
          options: [
            {
              value: 'src-a',
              ref: 'src-a@1.0.0',
              label: 'Source A',
              description: 'A source system.',
              standards: [],
            },
          ],
          answer: answers.source,
        },
        {
          key: 'target',
          question: 'Which system are you moving to?',
          multiple: false,
          options: [
            {
              value: 'tgt-b',
              ref: 'tgt-b@2.0.0',
              label: 'Target B',
              description: '',
              standards: [],
            },
          ],
          answer: answers.target,
        },
        {
          key: 'pattern',
          question: 'What kind of move is it?',
          multiple: false,
          options: [
            { value: 'cross_product', label: 'Move from one product to a different product' },
          ],
          answer: answers.pattern,
        },
      ],
      suggestions: answers.source
        ? [
            {
              slot: 'source.adapter',
              ref: 'src-a@1.0.0',
              reason: 'Latest published version of the source system you chose.',
            },
          ]
        : [],
      problems: [],
      draft: complete ? { name: 'fixture-project' } : null,
      draft_yaml: complete ? yaml : null,
      check: complete
        ? { ok: true, blocking: 0, warnings: 0, issues: [], composition: null, open_decisions: [] }
        : null,
      complete,
    };
  };
  const validation = {
    ok: true,
    blocking: 0,
    warnings: 0,
    issues: [],
    composition: null,
    open_decisions: [],
  };
  const { requests } = await mockApi(page, {
    ...common,
    '/api/v1/projects/pr1': project(['blueprint:edit']),
    '/api/v1/packs': [],
    '/api/v1/tenants/t1/secrets': [],
    'POST /api/v1/projects/pr1/blueprint/validate': validation,
    'POST /api/v1/projects/pr1/blueprint-assistant': (_route: unknown, body: unknown) =>
      out((body as { answers: Record<string, unknown> }).answers),
  });
  await page.goto('/projects/pr1?tab=editor');
  await page.getByRole('button', { name: 'Blueprint assistant' }).click();
  const sheet = page.getByRole('dialog', { name: 'Blueprint assistant' });
  await expect(sheet.getByText('Nothing is saved yet')).toBeVisible();
  await sheet.getByRole('radio', { name: /Source A/ }).check();
  await axe(page);
  await sheet.getByRole('button', { name: 'Next' }).click();
  await expect(
    sheet.getByText('Latest published version of the source system you chose.'),
  ).toBeVisible();
  await sheet.getByRole('radio', { name: /Target B/ }).check();
  await sheet.getByRole('button', { name: 'Next' }).click();
  await sheet.getByRole('radio', { name: /different product/ }).check();
  await sheet.getByRole('button', { name: 'See the draft' }).click();
  await expect(sheet.getByText('No blocking problems', { exact: true })).toBeVisible();
  await expect(sheet.getByLabel('Draft blueprint (YAML)')).toContainText('name: fixture-project');
  await axe(page);
  await sheet.getByRole('button', { name: 'Use this draft in the editor' }).click();
  await expect(sheet).toBeHidden();
  await expect(page.getByRole('textbox', { name: /Blueprint file \(YAML\)/ })).toHaveValue(yaml);
  await expect(page.getByText('Unsaved changes')).toBeVisible();
  // The assistant saved nothing: no version was posted.
  expect(requests.some((r) => r.path.endsWith('/blueprint/versions'))).toBe(false);
  await axe(page);
});
