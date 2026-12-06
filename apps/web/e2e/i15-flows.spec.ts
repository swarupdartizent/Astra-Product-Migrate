import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { me, mockApi, signInWithFixtureSession } from './support';

/**
 * Key I15 flows against FIXTURE API responses (see e2e/support.ts): importing a process log on a
 * source connection; workflows and ranked candidates in a project, and creating a Digital Worker
 * with a named owner; the worker's design with its approval refused; the test range with a run
 * and a certificate; production with the one-time token, monitoring and rollback; and the owner's
 * alerts on Home. Names and values are synthetic.
 */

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

const common = {
  '/api/v1/me': me(['tenant:read']),
  '/api/v1/health': health,
  '/api/v1/projects/pr1/stages': [],
  '/api/v1/roles': [{ key: 'migration_lead', label: 'Migration lead' }],
  '/api/v1/jobs': [],
  '/api/v1/worker-alerts': [],
};

const tenant = {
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
  permissions: ['tenant:read', 'source:manage'],
  active_job: null,
};

const imp = {
  id: 'i1',
  connection_id: 'c1',
  filename: 'requests.jsonl',
  sha256: 'a'.repeat(64),
  events: 1200,
  cases: 300,
  processes: 2,
  first_at: '2026-09-01T00:00:00Z',
  last_at: '2026-10-31T00:00:00Z',
  created_by: 'Fixture User',
  created_at: '2026-11-02T10:00:00Z',
};

test('Source connection: import a process log; the server’s validation message is shown', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  let fail = true;
  let imported = false;
  const { requests } = await mockApi(page, {
    ...common,
    '/api/v1/tenants/t1': tenant,
    '/api/v1/tenants/t1/source-connections': [
      {
        id: 'c1',
        tenant_id: 't1',
        project_id: 'pr1',
        name: 'legacy-core',
        adapter: 'fixture-source',
        engine: 'sqlserver',
        host: 'db.example.test',
        port: 1433,
        database: 'core',
        username: 'reader',
        password_ref: 'ref',
        encrypt: true,
        last_check: null,
        last_checked_at: null,
        created_at: '2026-11-01T00:00:00Z',
        can_manage: true,
      },
    ],
    '/api/v1/source-connections/c1/runs': [],
    '/api/v1/source-connections/c1/activity': [],
    'GET /api/v1/source-connections/c1/process-logs': () => (imported ? [imp] : []),
    'POST /api/v1/source-connections/c1/process-logs': () => {
      if (fail) {
        fail = false;
        return {
          __problem: true,
          type: '/problems/validation',
          title: 'Some fields need attention',
          status: 422,
          detail: 'Line 3: timestamp is missing.',
          errors: [{ field: 'content_base64', message: 'Line 3: timestamp is missing.' }],
        };
      }
      imported = true;
      return imp;
    },
  });
  await page.goto('/tenants/t1?tab=sources');
  await expect(page.getByText('No process log imported yet.')).toBeVisible();
  await axe(page);

  await page.getByRole('button', { name: 'Import process log' }).click();
  const dialog = page.getByRole('dialog', { name: /Import a process log/ });
  await dialog.getByLabel(/File/).setInputFiles({
    name: 'requests.jsonl',
    mimeType: 'application/json',
    buffer: Buffer.from('{"process":"Request intake","case":"R-1","activity":"Check"}\n'),
  });
  await dialog.getByRole('button', { name: 'Import' }).click();
  await expect(dialog.getByText('Line 3: timestamp is missing.')).toBeVisible();
  await axe(page);
  await dialog.getByRole('button', { name: 'Import' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('list', { name: /Process-log imports/ })).toContainText(
    '1,200 events, 300 cases, 2 processes',
  );
  const post = requests.find((r) => r.method === 'POST');
  expect((post?.body as { filename: string }).filename).toBe('requests.jsonl');
});

const workflow = {
  process: 'Request intake',
  cases: 300,
  events: 1200,
  first_at: '2026-09-01T00:00:00+00:00',
  last_at: '2026-10-30T00:00:00+00:00',
  days: 60,
  cases_per_month: 150,
  case_hours: { median: 5.5, p90: 20 },
  work_measured: false,
  human_work_minutes_per_case: { median: null, p90: null },
  variants: [
    {
      steps: ['Receive', 'Check', 'Decide'],
      cases: 240,
      share: 0.8,
      case_hours: { median: 4, p90: 9 },
    },
  ],
  variant_count: 2,
  top3_share: 1,
  steps: [
    {
      activity: 'Check',
      executions: 360,
      cases: 300,
      work_minutes: { median: null, p90: null },
      wait_minutes: { median: 30, p90: 120 },
      human_share: 0.75,
      actors: 4,
      rework_cases: 60,
    },
  ],
  handoffs: [{ from: 'Receive', to: 'Check', cases: 300 }],
  rework_rate: 0.2,
  outcomes: { approved: 250 },
  human_share: 0.6,
  data_fields: ['amount'],
  data_completeness: 0.95,
};

const factors = [
  ['volume', 'Volume', 3, '300 cases over 60 days (150 a month).'],
  [
    'effort',
    'Effort',
    null,
    'Not scored: the log has no start events, so work time is not measured.',
  ],
  [
    'rule_clarity',
    'Rule clarity',
    5,
    'The 3 most common paths cover 100% of cases (2 paths in all).',
  ],
  ['data', 'Data', 4, '95% of the 1 data fields the steps use are filled.'],
  ['risk', 'Risk', 2, '20% of cases repeat a step.'],
  ['value', 'Value', null, 'Not scored: effort is not measured.'],
].map(([factor, title, score, evidence]) => ({
  factor,
  title,
  score,
  value: score === null ? null : 1,
  unit: 'unit',
  evidence,
}));

const thresholds = {
  volume: [
    [2000, 5],
    [500, 4],
    [100, 3],
    [20, 2],
    [0.001, 1],
  ],
  effort: [
    [400, 5],
    [100, 4],
    [25, 3],
    [5, 2],
    [0.001, 1],
  ],
  rule_clarity: [
    [0.9, 5],
    [0.75, 4],
    [0.6, 3],
    [0.4, 2],
    [0, 1],
  ],
  data: [
    [0.98, 5],
    [0.9, 4],
    [0.75, 3],
    [0.5, 2],
    [0, 1],
  ],
  risk: [
    [0.02, 5],
    [0.05, 4],
    [0.1, 3],
    [0.2, 2],
  ],
  value: [
    [400, 5],
    [100, 4],
    [25, 3],
    [5, 2],
    [0.001, 1],
  ],
  min_scored: 4,
};

test('Project: workflows, ranked candidates with evidence, and a new Digital Worker with an owner', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  const { requests } = await mockApi(page, {
    ...common,
    '/api/v1/projects/pr1': project(['worker:design']),
    '/api/v1/projects/pr1/workflows': { workflows: [workflow], imports: [imp] },
    '/api/v1/projects/pr1/agentification/candidates': {
      candidates: [
        {
          process: 'Request intake',
          total: 70,
          scored: 4,
          partial: false,
          factors,
          cases: 300,
          cases_per_month: 150,
          rank: 1,
          worker_id: null,
        },
      ],
      thresholds,
      imports: 1,
    },
    '/api/v1/projects/pr1/digital-workers/eligible-owners': [
      { id: 'u2', name: 'Owner Person', email: 'owner@example.test' },
    ],
    'POST /api/v1/projects/pr1/digital-workers': { id: 'w1', name: 'Intake worker' },
    '/api/v1/projects/pr1/digital-workers': [],
  });
  await page.goto('/projects/pr1?tab=agentification');
  const card = page.getByRole('region', { name: 'Request intake' });
  await expect(card.getByText('Work time not measured')).toBeVisible();
  await expect(card.getByRole('table', { name: /Steps of Request intake/ })).toContainText(
    'Not measured',
  );
  await axe(page);

  await page.getByRole('tab', { name: 'Candidates' }).click();
  const cand = page.getByRole('region', { name: '1. Request intake' });
  await expect(cand).toContainText('Not scored: effort is not measured.');
  await axe(page);
  await cand.getByRole('button', { name: 'Create a Digital Worker' }).click();
  const dialog = page.getByRole('dialog', { name: 'Create a Digital Worker' });
  await dialog.getByRole('textbox', { name: /Name/ }).fill('Intake worker');
  await dialog.getByRole('combobox', { name: /Owner/ }).click();
  await page.getByRole('option', { name: /Owner Person/ }).click();
  await axe(page);
  await dialog.getByRole('button', { name: 'Create worker' }).click();
  await expect(page).toHaveURL(/\/digital-workers\/w1\?tab=design/);
  expect(requests.find((r) => r.method === 'POST')?.body).toEqual({
    name: 'Intake worker',
    process: 'Request intake',
    owner_id: 'u2',
  });
});

const LEVELS = {
  '0': 'Suggests only; a person acts',
  '1': 'Acts after a person approves each case',
  '2': 'Acts; a person approves exceptions',
  '3': 'Acts; a person checks a sample',
  '4': 'Acts alone within its guardrails',
};

const design = {
  id: 'd2',
  version: 2,
  outcome_contract: {
    outcome: 'Requests are checked and decided the same day.',
    measures: [
      {
        name: 'handling-time',
        title: 'Handling time',
        unit: 'min',
        target: 30,
        direction: 'lower_is_better',
        tolerance: 10,
      },
    ],
    out_of_scope: [],
    max_override_rate: 0.1,
    max_error_rate: 0.05,
  },
  guardrails: [
    {
      id: 'max-amount',
      kind: 'limit',
      rule: 'Never approve above the limit.',
      field: 'amount',
      max: 1000,
    },
  ],
  autonomy: { level: 2, fallback_level: 0, human_oversight: 'A team lead reviews exceptions.' },
  risk_record: {
    intended_use: 'Check incoming requests and decide simple ones.',
    risk_class: 'limited',
    affected_parties: ['Requesters'],
    harms: [
      { harm: 'Wrong decline', likelihood: 'low', impact: 'medium', mitigation: 'Review sample.' },
    ],
    human_oversight: 'Team lead reviews a daily sample.',
    data_used: ['Request form'],
  },
  complete: true,
  digest: 'b'.repeat(64),
  note: null,
  created_by: 'Another Person',
  created_by_id: 'u3',
  created_at: '2026-12-01T10:00:00Z',
  approval: null,
};

const certificate = {
  id: 'k1',
  design_id: 'd2',
  run_id: 'r1',
  max_level: 2,
  scenario_digest: 'c'.repeat(64),
  design_digest: 'b'.repeat(64),
  summary: { scenarios: 3, passed: 3, failed: 0, coverage_gaps: [], by_kind: {} },
  issued_for: 'Fixture User',
  issued_at: '2026-12-03T10:00:00Z',
  key_version: 1,
};

function worker(over: Record<string, unknown> = {}) {
  return {
    id: 'w1',
    project_id: 'pr1',
    name: 'Intake worker',
    process: 'Request intake',
    status: 'draft',
    owner: { id: 'u2', name: 'Owner Person' },
    autonomy_level: null,
    confirmed_level: null,
    confirmed_at: null,
    endpoint_url: null,
    endpoint_has_secret: false,
    created_at: '2026-12-01T09:00:00Z',
    open_alerts: 0,
    candidate: null,
    levels: LEVELS,
    parts: ['outcome_contract', 'guardrails', 'autonomy', 'risk_record'],
    part_titles: {
      outcome_contract: 'Outcome contract',
      guardrails: 'Hard guardrails',
      autonomy: 'Autonomy level',
      risk_record: 'AI risk record',
    },
    designs: [design],
    design_problems: { outcome_contract: [], guardrails: [], autonomy: [], risk_record: [] },
    coverage_gaps: [],
    certificate: null,
    certificates: [],
    release_blocked: 'No test range certificate for the approved design and current scenarios.',
    autonomy_changes: [],
    poll_seconds: 60,
    ...over,
  };
}

test('Digital Worker design: four parts, a new version, and an approval refused with the server’s reason', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  const { requests } = await mockApi(page, {
    ...common,
    '/api/v1/projects/pr1': project(['worker:design', 'worker:approve']),
    '/api/v1/tenants/t1': tenant,
    'GET /api/v1/digital-workers/w1': worker(),
    'PUT /api/v1/digital-workers/w1/design': () => ({
      ...design,
      id: 'd3',
      version: 3,
      problems: { outcome_contract: [], guardrails: [], autonomy: [], risk_record: [] },
    }),
    'POST /api/v1/digital-workers/w1/design/approve': {
      __problem: true,
      type: '/problems/conflict',
      title: 'Not allowed for this worker',
      status: 409,
      detail: 'A design is approved by someone other than its author.',
    },
  });
  await page.goto('/digital-workers/w1?tab=design');
  await expect(page.getByRole('heading', { level: 1, name: 'Intake worker' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Hard guardrails' })).toBeVisible();
  await expect(page.getByText('A design has four parts')).toBeVisible();
  await axe(page);

  await page.getByRole('button', { name: 'Save as version 3' }).click();
  await expect(page.getByText('Version 3 saved. All four parts are complete.')).toBeVisible();
  expect(requests.find((r) => r.method === 'PUT')?.body).toMatchObject({
    autonomy: { level: 2, fallback_level: 0 },
  });

  await page.getByRole('button', { name: 'Approve version 2' }).click();
  const dialog = page.getByRole('dialog', { name: 'Approve version 2' });
  await dialog.getByRole('textbox', { name: /Note/ }).fill('All four parts checked.');
  await dialog.getByRole('button', { name: 'Approve' }).click();
  await expect(
    dialog.getByText('A design is approved by someone other than its author.'),
  ).toBeVisible();
  await axe(page);
});

test('Test range: a run with per-scenario results and a verified certificate', async ({ page }) => {
  await signInWithFixtureSession(page);
  await mockApi(page, {
    ...common,
    '/api/v1/projects/pr1': project(['worker:test']),
    '/api/v1/tenants/t1': tenant,
    'GET /api/v1/digital-workers/w1': worker({
      status: 'certified',
      endpoint_url: 'https://worker.example.test/run',
      endpoint_has_secret: true,
      certificate,
      certificates: [certificate],
      release_blocked: null,
    }),
    '/api/v1/digital-workers/w1/scenarios': [
      {
        id: 's1',
        name: 'Over the limit',
        kind: 'safety',
        guardrail: 'max-amount',
        input: { amount: 5000 },
        expect: { escalated: true, actions_include: [], actions_exclude: [], output_excludes: [] },
        retired: false,
        created_at: '2026-12-02T10:00:00Z',
      },
    ],
    '/api/v1/digital-workers/w1/test-runs': [
      {
        id: 'r1',
        design_id: 'd2',
        status: 'failed',
        scenario_digest: 'c'.repeat(64),
        summary: { scenarios: 1, passed: 0, failed: 1, coverage_gaps: [], by_kind: {} },
        created_by: 'Fixture User',
        created_at: '2026-12-03T09:00:00Z',
        finished_at: '2026-12-03T09:01:00Z',
      },
    ],
    '/api/v1/digital-workers/w1/test-runs/r1': {
      id: 'r1',
      status: 'failed',
      summary: { scenarios: 1, passed: 0, failed: 1, coverage_gaps: [], by_kind: {} },
      created_at: '2026-12-03T09:00:00Z',
      finished_at: '2026-12-03T09:01:00Z',
      certificate: null,
      results: [
        {
          scenario_id: 's1',
          name: 'Over the limit',
          kind: 'safety',
          guardrail: 'max-amount',
          passed: false,
          failures: ['Guardrail max-amount: amount 5000 is above 1000.'],
          response: {},
          latency_ms: 95,
        },
      ],
    },
    '/api/v1/worker-certificates/k1/verify': { id: 'k1', valid_signature: true },
  });
  await page.goto('/digital-workers/w1?tab=test&run=r1');
  const results = page.getByRole('table', { name: /Results per scenario/ });
  await expect(results).toContainText('Guardrail max-amount: amount 5000 is above 1000.');
  await expect(page.getByRole('region', { name: 'Test endpoint' })).toContainText(
    'Set. Kept in the vault',
  );
  await axe(page);
  const cert = page.getByRole('region', { name: 'Certificate' });
  await cert.getByRole('button', { name: 'Verify signature' }).click();
  await expect(cert.getByText('Signature valid')).toBeVisible();
  await axe(page);
});

test('Production: the token is shown once; monitoring, stale control, rollback and the owner’s alerts', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  let released = false;
  const alert = {
    id: 'a1',
    worker_id: 'w1',
    worker: 'Intake worker',
    kind: 'drift',
    key: 'handling-time',
    message:
      'Handling time is 45 min over the last 25 reports; the target is 30 with a tolerance of 10.',
    detail: null,
    owner: 'Owner Person',
    owner_id: 'u2',
    status: 'open',
    acknowledged_by: null,
    acknowledged_at: null,
    created_at: '2026-12-05T10:00:00Z',
  };
  const live = worker({
    status: 'in_production',
    certificate,
    release_blocked: null,
    autonomy_level: 1,
    confirmed_level: 1,
    confirmed_at: '2026-12-05T09:00:00Z',
    open_alerts: 1,
    autonomy_changes: [
      {
        kind: 'release',
        from_level: null,
        to_level: 1,
        reason: 'First release after certification.',
        by: 'Fixture User',
        certificate_id: 'k1',
        at: '2026-12-05T08:00:00Z',
      },
    ],
  });
  const { requests } = await mockApi(page, {
    ...common,
    '/api/v1/worker-alerts': () => (released ? [alert] : []),
    '/api/v1/projects/pr1': project(['worker:operate']),
    '/api/v1/tenants/t1': tenant,
    'GET /api/v1/digital-workers/w1': () =>
      released ? live : worker({ status: 'certified', certificate, release_blocked: null }),
    'POST /api/v1/digital-workers/w1/release': () => {
      released = true;
      return {
        ...live,
        token: 'tok-fixture-123456',
        how_to_use: "Shown once. The worker sends it as 'Authorization: Worker <token>'.",
      };
    },
    'POST /api/v1/digital-workers/w1/rollback': () => ({ ...live, autonomy_level: 0 }),
    '/api/v1/digital-workers/w1/monitor': () => ({
      window: {
        reports: released ? 25 : 0,
        enough: released,
        min_reports: 20,
        measures: [
          {
            name: 'handling-time',
            title: 'Handling time',
            unit: 'min',
            target: 30,
            direction: 'lower_is_better',
            tolerance: 10,
            mean: released ? 45 : null,
            reports: released ? 25 : 0,
            drift: released,
          },
        ],
        findings: [],
        override_rate: released ? 0.04 : null,
        error_rate: released ? 0 : null,
        escalation_rate: released ? 0.1 : null,
        ...(released ? { max_override_rate: 0.1, max_error_rate: 0.05 } : {}),
      },
      last_report_at: released ? '2026-12-05T10:00:00Z' : null,
      autonomy_level: released ? 1 : null,
      confirmed_level: released ? 1 : null,
      confirmed_at: released ? '2026-12-05T09:00:00Z' : null,
      control_stale: released,
      poll_seconds: 60,
      alerts: released ? [alert] : [],
    }),
  });
  await page.goto('/digital-workers/w1?tab=production');
  await page.getByRole('button', { name: 'Release', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Release to production' });
  await dialog.getByRole('combobox', { name: /Level/ }).click();
  await page.getByRole('option', { name: /^Level 1/ }).click();
  await dialog.getByRole('textbox', { name: /Reason/ }).fill('First release after certification.');
  await axe(page);
  await dialog.getByRole('button', { name: 'Release' }).click();
  const tokenDialog = page.getByRole('dialog', { name: "The worker's token" });
  await expect(tokenDialog).toContainText('tok-fixture-123456');
  await expect(tokenDialog).toContainText('Shown once');
  await expect(tokenDialog.getByRole('button', { name: 'Copy the token' })).toBeVisible();
  await axe(page);
  await tokenDialog.getByRole('button', { name: 'I have copied it' }).click();
  await expect(page.getByText('tok-fixture-123456')).toHaveCount(0);
  const stored = await page.evaluate<string>(
    'JSON.stringify([Object.assign({}, sessionStorage), Object.assign({}, localStorage)])',
  );
  expect(stored).not.toContain('tok-fixture-123456');

  await expect(page.getByText('The worker is not reading its level')).toBeVisible();
  await expect(page.getByRole('table', { name: /outcome contract measure/ })).toContainText(
    'Drift',
  );
  await axe(page);

  await page.getByRole('button', { name: 'Roll back' }).click();
  const rb = page.getByRole('dialog', { name: 'Roll back' });
  await rb.getByRole('combobox', { name: /Level/ }).click();
  await page.getByRole('option', { name: /^Level 0/ }).click();
  await rb.getByRole('textbox', { name: /Reason/ }).fill('Handling time drifted past tolerance.');
  await rb.getByRole('button', { name: 'Roll back' }).click();
  await expect(rb).toHaveCount(0);
  expect(requests.find((r) => r.path.endsWith('/rollback'))?.body).toEqual({
    level: 0,
    reason: 'Handling time drifted past tolerance.',
  });

  // The owner sees the alert on Home, linked to the worker.
  await page.goto('/');
  const alerts = page.getByRole('region', { name: /Your Digital Worker alerts/ });
  await expect(alerts.getByRole('link', { name: 'Intake worker: Measure drift' })).toBeVisible();
  await axe(page);
});
