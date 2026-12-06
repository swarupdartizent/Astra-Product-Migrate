import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { me, mockApi, signInWithFixtureSession } from './support';

/**
 * Key I14 flows against FIXTURE API responses (see e2e/support.ts): approving the items of one
 * evidence pattern together (compliance-critical left out); confidence calibration on the
 * Releases page; estimate accuracy per wave in the plan; and Complexity Index versions,
 * recalibration and a contracted band in a programme. Names and values are synthetic.
 */

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const health = { status: 'ok', version: '0.0.0-fixture', checks: [] };

async function axe(page: Page) {
  await page.evaluate('window.scrollTo(0, 0)');
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(results.violations, JSON.stringify(results.violations, null, 2)).toEqual([]);
}

const project = {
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
  permissions: ['stage:manage', 'review:resolve'],
  roles: ['migration_lead'],
};

const projectCommon = {
  '/api/v1/me': me(['tenant:read']),
  '/api/v1/health': health,
  '/api/v1/projects/pr1': project,
  '/api/v1/projects/pr1/stages': [],
  '/api/v1/roles': [{ key: 'migration_lead', label: 'Migration lead' }],
  '/api/v1/jobs': [],
};

const PAT = 'mapping:code-list';

function reviewItem(over: Record<string, unknown> = {}) {
  return {
    id: 'm1',
    project_id: 'pr1',
    kind: 'decision',
    title: 'Map code list A',
    question: 'Which target code applies?',
    options: ['Keep', 'Drop'],
    context: {},
    owner_role: 'migration_lead',
    owner_role_label: 'Migration lead',
    owner_user: null,
    requested_by: 'mapping',
    requested_by_type: 'system',
    agent_run_id: null,
    status: 'open',
    resolution: null,
    resolution_note: null,
    resolved_by: null,
    resolved_at: null,
    created_at: '2026-11-15T10:00:00Z',
    can_resolve: true,
    cannot_resolve_reason: null,
    flagged_text: null,
    stream: 'data',
    segment: 'table',
    subject_type: 'mapping',
    risk: 'medium',
    confidence: null,
    compliance: 'none',
    compliance_controls: [],
    required_approvals: 1,
    approvals: [],
    owner_user_id: null,
    agent: null,
    pattern_key: PAT,
    evidence: [],
    outcome: null,
    changed_value: null,
    follow_up_run_id: null,
    priority: 210,
    priority_reasons: ['medium risk'],
    can_assign_reviewer: false,
    ...over,
  };
}

const m1 = reviewItem();
const m2 = reviewItem({ id: 'm2', title: 'Map code list B', risk: 'high' });
const crit = reviewItem({ id: 'c1', title: 'Critical code list', compliance: 'critical' });

test('Review queue: approve a pattern’s items together, critical items left out', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  let decided = false;
  const { requests } = await mockApi(page, {
    ...projectCommon,
    '/api/v1/projects/pr1/review-queue': () => ({
      items: decided ? [crit] : [m2, m1, crit],
      total: decided ? 1 : 3,
      facets: {},
      groups: decided ? [] : [{ pattern_key: PAT, count: 3, example_title: 'Map code list A' }],
      can_decide_any: true,
    }),
    'GET /api/v1/projects/pr1/review-bulk': {
      pattern_key: PAT,
      eligible: [m2, m1],
      excluded: [
        {
          item: crit,
          reason: 'Compliance-critical: decide it on its own, with its named reviewer.',
        },
      ],
      options: ['Keep', 'Drop'],
      first_approver_options: {},
      can_bulk: true,
      reason: null,
      max_items: 200,
    },
    'POST /api/v1/projects/pr1/review-bulk': () => {
      decided = true;
      return { batch_id: 'b1', items: 2, approved: 2, approval_recorded: 0 };
    },
  });
  await page.goto('/projects/pr1?tab=reviews');
  await page.getByRole('button', { name: 'Approve together: Map code list A' }).click();
  const dialog = page.getByRole('dialog', { name: 'Approve together' });
  await expect(dialog.getByRole('group', { name: /Items to approve \(2 of 2/ })).toBeVisible();
  await expect(dialog.getByRole('region', { name: 'Left out (1)' })).toContainText(
    'Compliance-critical: decide it on its own',
  );
  await axe(page);

  await dialog.getByRole('radio', { name: 'Keep' }).check();
  await dialog.getByRole('textbox', { name: /Reason/ }).fill('Same code list fix for both.');
  await dialog.getByRole('button', { name: 'Approve 2 items' }).click();
  await expect(dialog).toHaveCount(0);
  expect(requests.find((r) => r.method === 'POST')?.body).toEqual({
    pattern_key: PAT,
    option: 'Keep',
    note: 'Same code list fix for both.',
    item_ids: ['m2', 'm1'],
  });
  await expect(page.getByRole('status').filter({ hasText: 'Approved together' })).toContainText(
    'Approved 2 item(s).',
  );
  await axe(page);
});

test('Releases: confidence calibration per source, bins and thresholds', async ({ page }) => {
  await signInWithFixtureSession(page);
  const bins = Array.from({ length: 10 }, (_, i) => ({
    low: i / 10,
    high: (i + 1) / 10,
    items: i === 9 ? 10 : 0,
    mean_confidence: i === 9 ? 0.9 : null,
    accuracy: i === 9 ? 0.6 : null,
  }));
  await mockApi(page, {
    '/api/v1/me': me(['tenant:read', 'golden:run']),
    '/api/v1/health': health,
    '/api/v1/roles': [],
    '/api/v1/jobs': [],
    'GET /api/v1/releases': { releases: [], can_record: true },
    'GET /api/v1/evaluation/calibration': {
      sources: [
        {
          source: 'fixture-mapper',
          kind: 'agent',
          items: 10,
          right: 6,
          ece: 0.3,
          brier: 0.33,
          mean_confidence: 0.9,
          accuracy: 0.6,
          direction: 'overconfident',
          enough_items: false,
          bins,
          thresholds: [0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95].map((t) => ({
            threshold: t,
            items: t <= 0.9 ? 10 : 0,
            accuracy: t <= 0.9 ? 0.6 : null,
          })),
        },
      ],
      unscored: { 'fixture-rules': 2 },
      bins: 10,
      min_items: 20,
      thresholds: [0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95],
      rule: 'Right = the reviewer approved exactly the suggested option. Rejected, changed or another option = wrong. Dismissed items do not score.',
    },
  });
  await page.goto('/releases');
  const table = page.getByRole('region', { name: 'Calibration by source' });
  await expect(table.getByRole('row', { name: /fixture-mapper/ })).toContainText(
    'Too few items to trust',
  );
  await expect(table.getByRole('row', { name: /fixture-mapper/ })).toContainText('Overconfident');
  await expect(
    page.getByRole('region', { name: 'Reliability of fixture-mapper' }).getByRole('row', {
      name: /90–100%/,
    }),
  ).toContainText('+30.0 pts');
  await expect(
    page.getByRole('region', { name: 'Thresholds of fixture-mapper' }).getByRole('row', {
      name: /^90%/,
    }),
  ).toContainText('60.0%');
  await expect(page.getByText('fixture-rules: 2 item(s)')).toBeVisible();
  await axe(page);
});

test('Plan: estimate accuracy per wave, trend and calibration factors', async ({ page }) => {
  await signInWithFixtureSession(page);
  await mockApi(page, {
    ...projectCommon,
    '/api/v1/projects/pr1/plan': {
      ready: true,
      blueprint_version: 3,
      notes: [],
      missing_packs: [],
      estimation: [],
      compliance_packs: [],
      max_task_hours: 40,
      discovery_run_id: null,
      delta_run_id: null,
      target_adapter: null,
      counts: { scope: 3 },
      scope_approved: 3,
      estimate: { low: 30, likely: 42, high: 60, tasks: 6 },
      waves_fit: true,
      cutover_choice: null,
      latest_baseline: null,
      approved_baseline_id: null,
      baseline_awaiting_approval: false,
      can_approve_waiting: false,
      can_manage: true,
      can_approve: true,
    },
    '/api/v1/projects/pr1/plan/estimate-accuracy': {
      waves: [
        {
          wave: 'W1',
          name: 'Wave 1',
          tasks: 2,
          planned_hours: 20,
          actual_hours: 30,
          error_pct: 50,
          mean_abs_error_pct: 50,
          within_range_pct: 0,
          calibrated_tasks: 0,
          overridden_tasks: 0,
        },
        {
          wave: 'W2',
          name: 'Wave 2',
          tasks: 3,
          planned_hours: 40,
          actual_hours: 42,
          error_pct: 5,
          mean_abs_error_pct: 6.7,
          within_range_pct: 100,
          calibrated_tasks: 2,
          overridden_tasks: 1,
        },
      ],
      trend: { from_wave: 'Wave 1', to_wave: 'Wave 2', from: 50, to: 6.7, direction: 'improving' },
      factors: {
        'R-A': {
          factor: 1.5,
          samples: 4,
          past_tasks: ['t1', 't2', 't3', 't4'],
          note: 'Calibrated on 4 past task(s): median actual/estimate 1.50.',
        },
      },
      tasks_with_actuals: 5,
      min_samples: 3,
      definitions: {
        error_pct:
          '(actual − planned) ÷ planned, over the wave’s tasks with actuals; positive means the work took longer than planned',
        mean_abs_error_pct: 'Mean of |actual − planned| ÷ planned per task',
        within_range_pct:
          'Share of tasks whose actual hours fell inside the planned low–high range',
      },
    },
  });
  await page.goto('/projects/pr1?tab=plan&section=accuracy');
  await expect(page.getByRole('tab', { name: 'Estimate accuracy', selected: true })).toBeVisible();
  await expect(page.getByText(/Estimates are improving/)).toBeVisible();
  await expect(
    page
      .getByRole('region', { name: 'Estimate accuracy per wave' })
      .getByRole('row', { name: /Wave 1/ }),
  ).toContainText('+50.0%');
  await expect(
    page.getByRole('region', { name: 'Calibration factors per rule' }).getByRole('row', {
      name: /R-A/,
    }),
  ).toContainText('Calibrated');
  await axe(page);
});

// ---------- Programme ----------

const PR = '/api/v1/programmes/p1';
const MEASURES: [string, string, number][] = [
  ['tables', 'Tables', 0.5],
  ['code_objects', 'Code objects', 0.5],
];

const detail = {
  id: 'p1',
  name: 'Fixture programme',
  description: 'Installed base upgrade',
  source_adapter: null,
  target_adapter: null,
  blueprint_template: null,
  packs: [],
  segments: [],
  band_effort_weeks: { simple: 8, medium: 16, complex: 26 },
  mci: {
    measures: MEASURES.map(([key, label]) => ({ key, label })),
    weights: Object.fromEntries(MEASURES.map(([k, , w]) => [k, w])),
    ranges: { tables: [50, 1500], code_objects: [0, 800] },
    bands: { simple: 35, medium: 65 },
  },
  partners: [],
  waves: [{ key: 'W1', name: 'Wave one', start: '2027-01-04', end: '2027-03-01' }],
  customers: [{ id: 't1', name: 'Customer One', partner_id: null, segment: null }],
  scope: 'programme',
  can_manage: true,
  can_scan: true,
};

const programmeCommon = {
  '/api/v1/me': me(['tenant:read', 'programme:manage']),
  '/api/v1/health': health,
  '/api/v1/roles': [],
  '/api/v1/jobs': [],
  [`GET ${PR}`]: detail,
};

const v1 = {
  number: 1,
  source: 'starting',
  after_wave: null,
  weights: { tables: 0.5, code_objects: 0.5 },
  ranges: { tables: [50, 1500], code_objects: [0, 800] },
  bands: { simple: 35, medium: 65 },
  basis: {},
  reason: 'The programme’s starting assumptions, recorded before the first change.',
  created_by: 'Fixture Owner',
  created_at: '2026-11-18T09:00:00Z',
};

test('Programme: index versions, a recalibration preview applied with a reason', async ({
  page,
}) => {
  await signInWithFixtureSession(page);
  let stored = false;
  const v2 = {
    ...v1,
    number: 2,
    source: 'recalibration',
    after_wave: 'W1',
    weights: { tables: 0.3571, code_objects: 0.6429 },
    basis: { samples: 4, blend: 0.2857 },
    reason: 'Wave one actual effort is in for all four customers.',
    created_at: '2026-11-20T09:00:00Z',
  };
  const { requests } = await mockApi(page, {
    ...programmeCommon,
    [`GET ${PR}/mci/versions`]: () => ({
      versions: stored ? [v2, v1] : [v1],
      current_version: stored ? 2 : 1,
      current: { weights: stored ? v2.weights : v1.weights, ranges: v1.ranges, bands: v1.bands },
      contracts: [],
      can_manage: true,
    }),
    [`POST ${PR}/mci/recalibration`]: (_route: unknown, body: unknown) => {
      const apply = (body as { apply: boolean }).apply;
      if (apply) stored = true;
      return {
        applied: apply,
        after_wave: 'W1',
        waves_included: ['W1'],
        samples: 4,
        skipped: { not_in_included_waves: 0, no_scan: 0, no_actual_effort: 1, unreachable: 0 },
        current_version: 1,
        current_weights: v1.weights,
        min_samples: 3,
        plan_number: 1,
        can_apply: true,
        reason: null,
        fitted_weights: { tables: 0, code_objects: 1 },
        proposed_weights: v2.weights,
        blend: 0.2857,
        intercept_hours: 210.4,
        fit: { correlation_before: 0.81, correlation_after: 0.97 },
        band_changes: [
          {
            customer_id: 't1',
            customer: 'Customer One',
            from: 'simple',
            to: 'simple',
            score_from: 12.5,
            score_to: 12.5,
            contracted: true,
          },
        ],
        customers_used: ['t1', 't2', 't3', 't4'],
        method:
          'Non-negative least squares of actual hours on the normalised measures (free intercept), weights scaled to add up to 1, then blended with the current weights by n ÷ (n + 10).',
        ...(apply ? { version: v2 } : {}),
      };
    },
  });
  await page.goto('/programmes/p1?section=index');
  await expect(page.getByRole('region', { name: 'Version history' })).toContainText(
    'Starting assumptions',
  );
  await axe(page);

  await page.getByRole('combobox', { name: /Use actual effort up to/ }).click();
  await page.getByRole('option', { name: 'Wave one (W1)' }).click();
  await page.getByRole('button', { name: 'Preview' }).click();
  const weights = page.getByRole('region', { name: 'Proposed weights' });
  await expect(weights.getByRole('row', { name: /Code objects/ })).toContainText('+0.1429');
  await expect(
    page.getByRole('region', { name: 'Band changes' }).getByRole('row', { name: /Customer One/ }),
  ).toContainText('Kept: contracted');
  await axe(page);

  await page
    .getByRole('textbox', { name: /Reason for the new weights/ })
    .fill('Wave one actual effort is in for all four customers.');
  await page.getByRole('button', { name: 'Apply as version 2' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Version 2 stored' })).toBeVisible();
  expect(requests.filter((r) => r.method === 'POST').map((r) => r.body)).toEqual([
    { after_wave: 'W1', apply: false },
    {
      after_wave: 'W1',
      apply: true,
      reason: 'Wave one actual effort is in for all four customers.',
    },
  ]);
  await expect(
    page.getByRole('region', { name: 'Weights by version' }).getByRole('row', { name: /Tables/ }),
  ).toContainText('−0.1429 from v1');
  await axe(page);
});

test('Fleet: contract a customer’s band', async ({ page }) => {
  await signInWithFixtureSession(page);
  let contracted = false;
  const { requests } = await mockApi(page, {
    ...programmeCommon,
    [`GET ${PR}/fleet`]: () => ({
      customers: [
        {
          customer_id: 't1',
          customer: 'Customer One',
          segment: null,
          partner_id: null,
          consent: true,
          scan: null,
          index: {
            band: 'medium',
            score: 42.5,
            contracted,
            weights_version: 1,
            contract_reference: contracted ? 'Order PO-1001' : null,
            contracted_at: contracted ? '2026-11-20T10:00:00Z' : null,
          },
        },
      ],
      segments: [],
      scope: 'programme',
      weights_version: 1,
    }),
    [`POST ${PR}/customers/t1/band-contract`]: () => {
      contracted = true;
      return {
        customer_id: 't1',
        band: 'medium',
        score: 42.5,
        weights_version: 1,
        reference: 'Order PO-1001',
      };
    },
  });
  await page.goto('/programmes/p1?section=fleet');
  await page.getByRole('button', { name: 'Contract band of Customer One…' }).click();
  const dialog = page.getByRole('dialog', { name: 'Contract band: Customer One' });
  await expect(dialog).toContainText('The band then never changes');
  await axe(page);
  await dialog.getByRole('textbox', { name: /reference/ }).fill('Order PO-1001');
  await dialog.getByRole('button', { name: 'Contract band' }).click();
  await expect(dialog).toHaveCount(0);
  expect(requests.find((r) => r.method === 'POST')?.body).toEqual({ reference: 'Order PO-1001' });
  const row = page.getByRole('region', { name: 'Fleet customers' }).getByRole('row', {
    name: /Customer One/,
  });
  await expect(row).toContainText('Contracted');
  await expect(row).toContainText('Contract Order PO-1001, weights version 1');
  await expect(page.getByRole('button', { name: /Contract band of/ })).toHaveCount(0);
  await axe(page);
});
