import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { EstimateAccuracy } from '@/api/planning-types';
import type {
  Fleet,
  MciVersion,
  MciVersions,
  ProgrammeDetail,
  Recalibration,
} from '@/api/programmes-types';
import type { CalibrationReport, CalibrationSource } from '@/api/releases-types';
import type { Project, ReviewBulkPreview } from '@/api/types';
import { reviewItem, reviewQueue } from '@/test/review-fixtures';
import { jsonResponse, renderWithRouter } from '@/test/utils';
import { AccuracyView } from './plan/AccuracyView';
import { formatPct, trendSentence } from './plan/model';
import { contractReferenceError, weightChange } from './programmes/model';
import { ProgrammePage } from './programmes/ProgrammePage';
import { CalibrationSection } from './releases/Calibration';
import { binLabel, directionInfo, formatGap, formatRate } from './releases/model';
import { bulkResultText, bulkSelection, validateBulk } from './review/model';
import { ReviewWorkbenchTab } from './review/ReviewWorkbenchTab';

// Test fixtures only: shapes follow /api/v1 (I14 learning from delivered work: api/routes/review.py,
// releases.py, planning.py and programmes.py); names and values are synthetic.
const fetchMock = vi.fn<typeof fetch>();
type Handler = (init: RequestInit | undefined, url: URL) => Response;
let routes: Record<string, Handler> = {};

beforeEach(() => {
  routes = {
    '/api/v1/me': () =>
      jsonResponse({
        id: '00000000-0000-4000-8000-000000000001',
        email: 'fixture.user@example.test',
        display_name: 'Fixture User',
        mfa: true,
        roles: [],
        permissions: ['tenant:read', 'golden:run', 'programme:manage'],
      }),
  };
  fetchMock.mockImplementation((input, init) => {
    const raw = typeof input === 'string' ? input : (input as Request).url;
    const url = new URL(raw, 'http://localhost');
    const key = `${init?.method ?? 'GET'} ${url.pathname}`;
    const handler = routes[key] ?? routes[url.pathname];
    return handler
      ? Promise.resolve(handler(init, url))
      : Promise.reject(new TypeError(`unexpected ${key}`));
  });
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const A = '/api/v1';

function calls(method: string, path: string): number {
  return fetchMock.mock.calls.filter(
    ([input, init]) =>
      (init?.method ?? 'GET') === method &&
      new URL(typeof input === 'string' ? input : (input as Request).url, 'http://localhost')
        .pathname === path,
  ).length;
}

function bodyOf(method: string, path: string): unknown {
  const call = [...fetchMock.mock.calls]
    .reverse()
    .find(
      ([input, init]) =>
        init?.method === method &&
        new URL(typeof input === 'string' ? input : (input as Request).url, 'http://localhost')
          .pathname === path,
    );
  const body = call?.[1]?.body;
  return typeof body === 'string' ? (JSON.parse(body) as unknown) : undefined;
}

function problem(status: number, title: string, detail?: string): Response {
  return jsonResponse(
    { type: `/problems/${String(status)}`, title, status, ...(detail ? { detail } : {}) },
    status,
    'application/problem+json',
  );
}

function rowCells(container: HTMLElement, header: string | RegExp): string[] {
  const th = within(container).getByRole('rowheader', { name: header });
  const tr = th.closest('tr');
  return tr ? [...tr.querySelectorAll('td')].map((td) => td.textContent) : [];
}

// ---------------------------------------------------------------- bulk approval

const project: Project = {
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
  permissions: ['review:resolve'],
  roles: [],
};

const PAT = 'mapping:code-list';
const m1 = reviewItem({ id: 'm1', title: 'Map code list A', pattern_key: PAT, risk: 'low' });
const m2 = reviewItem({ id: 'm2', title: 'Map code list B', pattern_key: PAT, risk: 'high' });
const m3 = reviewItem({
  id: 'm3',
  title: 'Map code list C',
  pattern_key: PAT,
  required_approvals: 2,
  compliance: 'relevant',
});
const crit = reviewItem({
  id: 'c1',
  title: 'Critical code list',
  pattern_key: PAT,
  compliance: 'critical',
});

function preview(over: Partial<ReviewBulkPreview> = {}): ReviewBulkPreview {
  return {
    pattern_key: PAT,
    eligible: [m2, m1, m3],
    excluded: [
      {
        item: crit,
        reason: 'Compliance-critical: decide it on its own, with its named reviewer.',
      },
    ],
    options: ['Keep', 'Drop'],
    first_approver_options: { m3: 'Keep' },
    can_bulk: true,
    reason: null,
    max_items: 200,
    ...over,
  };
}

const queue = reviewQueue([m2, m1, m3, crit], {
  groups: [{ pattern_key: PAT, count: 4, example_title: 'Map code list A' }],
});

describe('bulk approval model', () => {
  it('keeps at least two items, the first approver’s option and a 10-character reason', () => {
    const p = preview();
    expect(bulkSelection(p, ['m1'])).toEqual(['m2', 'm3']);
    const e = validateBulk({ option: 'Drop', note: 'short', unchecked: ['m1', 'm2'] }, p);
    expect(e.item_ids).toMatch(/at least 2 items checked \(1 now\)/);
    expect(e.option).toMatch(/“Map code list C”: its first approver chose “Keep”/);
    expect(e.note).toMatch(/at least 10 characters, 5 so far/);
    expect(validateBulk({ option: 'Keep', note: 'Same fix for all.', unchecked: [] }, p)).toEqual(
      {},
    );
    expect(bulkResultText({ batch_id: 'b', items: 3, approved: 2, approval_recorded: 1 })).toBe(
      'Approved 2 item(s). 1 item(s) need two approvals: yours is recorded and they wait for a second approver.',
    );
  });
});

describe('Review queue: approve together', () => {
  it('previews, explains left-out items, submits the checked items and shows the result', async () => {
    let decided = false;
    routes[`GET ${A}/projects/pr1/review-queue`] = () =>
      jsonResponse(decided ? reviewQueue([crit]) : queue);
    routes[`GET ${A}/projects/pr1/review-bulk`] = (_i, url) => {
      expect(url.searchParams.get('pattern_key')).toBe(PAT);
      return jsonResponse(preview());
    };
    routes[`POST ${A}/projects/pr1/review-bulk`] = () => {
      decided = true;
      return jsonResponse({ batch_id: 'b1', items: 2, approved: 1, approval_recorded: 1 });
    };
    renderWithRouter(<ReviewWorkbenchTab project={project} />);
    await userEvent.click(
      await screen.findByRole(
        'button',
        { name: 'Approve together: Map code list A' },
        { timeout: 5000 },
      ),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Approve together' });
    const items = await within(dialog).findByRole('group', { name: /Items to approve \(3 of 3/ });
    expect(within(items).getAllByRole('checkbox')).toHaveLength(3);
    for (const box of within(items).getAllByRole('checkbox')) {
      expect(box).toBeChecked();
    }
    expect(within(items).getByText(/its first approver chose “Keep”/)).toBeInTheDocument();
    expect(within(items).getByText('High risk')).toBeInTheDocument();
    const left = within(dialog).getByRole('region', { name: 'Left out (1)' });
    expect(left).toHaveTextContent('Critical code list');
    expect(left).toHaveTextContent('Compliance-critical: decide it on its own');
    expect(left).toHaveTextContent(/decided one by one/);
    expect(
      within(dialog).getByText(/first approver of 1 item\(s\) chose this option/),
    ).toBeVisible();

    // Too few items, a clashing option and a short reason are caught before sending.
    await userEvent.click(within(items).getByRole('checkbox', { name: /Map code list A/ }));
    await userEvent.click(within(items).getByRole('checkbox', { name: /Map code list B/ }));
    await userEvent.click(within(dialog).getByRole('radio', { name: /Drop/ }));
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Reason/ }), 'Too short');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve 1 items' }));
    expect(within(dialog).getByText(/Keep at least 2 items checked/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Choose that option, or uncheck the item/)).toBeInTheDocument();
    expect(within(dialog).getByText(/at least 10 characters, 9 so far/)).toBeInTheDocument();
    expect(calls('POST', `${A}/projects/pr1/review-bulk`)).toBe(0);

    await userEvent.click(within(items).getByRole('checkbox', { name: /Map code list B/ }));
    await userEvent.click(within(dialog).getByRole('radio', { name: /Keep/ }));
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Reason/ }), ' for both.');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve 2 items' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(bodyOf('POST', `${A}/projects/pr1/review-bulk`)).toEqual({
      pattern_key: PAT,
      option: 'Keep',
      note: 'Too short for both.',
      item_ids: ['m2', 'm3'],
    });
    const result = screen
      .getAllByRole('status')
      .find((x) => x.textContent.includes('Approved together'));
    expect(result).toHaveTextContent('Approved 1 item(s). 1 item(s) need two approvals');
    await waitFor(() => expect(calls('GET', `${A}/projects/pr1/review-queue`)).toBe(2));
  });

  it('on a conflict shows the items that changed and reads the preview again', async () => {
    let reads = 0;
    routes[`GET ${A}/projects/pr1/review-queue`] = () => jsonResponse(queue);
    routes[`GET ${A}/projects/pr1/review-bulk`] = () => {
      reads += 1;
      return jsonResponse(
        reads === 1 ? preview({ first_approver_options: {} }) : preview({ eligible: [m2, m3] }),
      );
    };
    routes[`POST ${A}/projects/pr1/review-bulk`] = () =>
      problem(
        409,
        'Review item cannot be decided',
        'Nothing was approved. These items cannot be approved together now: Map code list A: already decided',
      );
    renderWithRouter(<ReviewWorkbenchTab project={project} />);
    await userEvent.click(
      await screen.findByRole(
        'button',
        { name: 'Approve together: Map code list A' },
        { timeout: 5000 },
      ),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Approve together' });
    await within(dialog).findByRole('group', { name: /Items to approve \(3 of 3/ });
    await userEvent.click(within(dialog).getByRole('radio', { name: /Keep/ }));
    await userEvent.type(
      within(dialog).getByRole('textbox', { name: /Reason/ }),
      'Same code list fix for all.',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve 3 items' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent('Nothing was approved');
    expect(alert).toHaveTextContent('Map code list A: already decided');
    expect(
      await within(dialog).findByRole('group', { name: /Items to approve \(2 of 2/ }),
    ).toBeInTheDocument();
    expect(reads).toBe(2);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('shows why a pattern cannot be approved together, without a form', async () => {
    routes[`GET ${A}/projects/pr1/review-queue`] = () => jsonResponse(queue);
    routes[`GET ${A}/projects/pr1/review-bulk`] = () =>
      jsonResponse(
        preview({
          eligible: [m1],
          options: ['Keep', 'Drop'],
          can_bulk: false,
          reason: 'Fewer than two items of this pattern can be approved together.',
        }),
      );
    renderWithRouter(<ReviewWorkbenchTab project={project} />);
    await userEvent.click(
      await screen.findByRole(
        'button',
        { name: 'Approve together: Map code list A' },
        { timeout: 5000 },
      ),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Approve together' });
    expect(
      await within(dialog).findByText(
        'Fewer than two items of this pattern can be approved together.',
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole('textbox', { name: /Reason/ })).toBeNull();
    expect(within(dialog).queryByRole('button', { name: /^Approve/ })).toBeNull();
    expect(within(dialog).getAllByRole('button', { name: 'Close' }).length).toBeGreaterThan(0);
  });

  it('offers nothing to someone who can decide nothing', async () => {
    routes[`GET ${A}/projects/pr1/review-queue`] = () =>
      jsonResponse({ ...queue, can_decide_any: false });
    renderWithRouter(<ReviewWorkbenchTab project={project} />);
    expect(await screen.findByRole('list', { name: 'Review items' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Approve together/ })).toBeNull();
  });
});

// ---------------------------------------------------------------- calibration

function source(over: Partial<CalibrationSource> = {}): CalibrationSource {
  return {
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
    bins: [
      ...Array.from({ length: 9 }, (_, i) => ({
        low: i / 10,
        high: (i + 1) / 10,
        items: 0,
        mean_confidence: null,
        accuracy: null,
      })),
      { low: 0.9, high: 1, items: 10, mean_confidence: 0.9, accuracy: 0.6 },
    ],
    thresholds: [0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95].map((t) => ({
      threshold: t,
      items: t <= 0.9 ? 10 : 0,
      accuracy: t <= 0.9 ? 0.6 : null,
    })),
    ...over,
  };
}

function report(over: Partial<CalibrationReport> = {}): CalibrationReport {
  return {
    sources: [
      source(),
      source({
        source: 'fixture-rules',
        kind: 'platform',
        items: 25,
        right: 25,
        ece: 0,
        brier: 0,
        mean_confidence: 1,
        accuracy: 1,
        direction: 'calibrated',
        enough_items: true,
      }),
    ],
    unscored: { 'fixture-rules': 2 },
    bins: 10,
    min_items: 20,
    thresholds: [0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95],
    rule: 'Right = the reviewer approved exactly the suggested option. Rejected, changed or another option = wrong. Dismissed items do not score.',
    ...over,
  };
}

describe('Confidence calibration', () => {
  it('formats rates, gaps, bins and directions', () => {
    expect(formatRate(0.6)).toBe('60.0%');
    expect(formatRate(null)).toBe('—');
    expect(formatGap(0.9, 0.6)).toBe('+30.0 pts');
    expect(formatGap(0.5, 0.8)).toBe('−30.0 pts');
    expect(binLabel(0.9, 1)).toBe('90–100%');
    expect(directionInfo('underconfident').label).toBe('Underconfident');
    expect(directionInfo(null).label).toBe('No items');
  });

  it('shows each source, its reliability bins, thresholds, the rule and unscored counts', async () => {
    routes[`GET ${A}/evaluation/calibration`] = () => jsonResponse(report());
    renderWithRouter(<CalibrationSection />);
    const table = await screen.findByRole('region', { name: 'Calibration by source' });
    const cells = rowCells(table, /fixture-mapper/);
    expect(cells.slice(0, 7)).toEqual(['10', '6', '90.0%', '60.0%', '+30.0 pts', '0.300', '0.330']);
    expect(cells[7]).toMatch(/Overconfident/);
    expect(within(table).getByRole('rowheader', { name: /fixture-mapper/ })).toHaveTextContent(
      'Too few items to trust',
    );
    expect(within(table).getByRole('rowheader', { name: /fixture-rules/ })).not.toHaveTextContent(
      'Too few',
    );
    expect(rowCells(table, /fixture-rules/)[7]).toMatch(/Calibrated/);

    const bins = screen.getByRole('region', { name: 'Reliability of fixture-mapper' });
    expect(within(bins).getAllByRole('row')).toHaveLength(2);
    expect(rowCells(bins, '90–100%').slice(0, 4)).toEqual(['10', '90.0%', '60.0%', '+30.0 pts']);
    const thresholds = screen.getByRole('region', { name: 'Thresholds of fixture-mapper' });
    expect(rowCells(thresholds, '90%')).toEqual(['10', '60.0%']);
    expect(rowCells(thresholds, '95%')).toEqual(['0', '—']);

    expect(screen.getByText(/Right = the reviewer approved exactly/)).toBeInTheDocument();
    expect(screen.getByText(/Fewer than 20 scored items/)).toBeInTheDocument();
    expect(screen.getByText('fixture-rules: 2 item(s)')).toBeInTheDocument();
  });

  it('says when nothing has been scored yet', async () => {
    routes[`GET ${A}/evaluation/calibration`] = () =>
      jsonResponse(report({ sources: [], unscored: {} }));
    renderWithRouter(<CalibrationSection />);
    expect(await screen.findByText('No scored items yet')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Calibration by source' })).toBeNull();
  });
});

// ---------------------------------------------------------------- estimate accuracy

function accuracy(over: Partial<EstimateAccuracy> = {}): EstimateAccuracy {
  return {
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
        actual_hours: 129,
        error_pct: 222.5,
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
      'R-B': {
        factor: 1,
        samples: 1,
        past_tasks: ['t9'],
        note: 'Not calibrated: 1 past task(s) with actuals; 3 are needed.',
      },
    },
    tasks_with_actuals: 5,
    min_samples: 3,
    definitions: {
      error_pct:
        '(actual − planned) ÷ planned, over the wave’s tasks with actuals; positive means the work took longer than planned',
      mean_abs_error_pct: 'Mean of |actual − planned| ÷ planned per task',
      within_range_pct: 'Share of tasks whose actual hours fell inside the planned low–high range',
    },
    ...over,
  };
}

describe('Estimate accuracy', () => {
  it('formats percentages and the trend', () => {
    expect(formatPct(50, true)).toBe('+50.0%');
    expect(formatPct(-12.5, true)).toBe('−12.5%');
    expect(formatPct(0, true)).toBe('0.0%');
    expect(formatPct(null)).toBe('—');
    expect(
      trendSentence({ from_wave: 'A', to_wave: 'B', from: 10, to: 20, direction: 'worsening' }),
    ).toMatch(/getting worse: .* rose from 10.0% in A to 20.0% in B/);
  });

  it('shows the error per wave with definitions, the trend and the factors per rule', async () => {
    routes[`GET ${A}/projects/pr1/plan/estimate-accuracy`] = () => jsonResponse(accuracy());
    renderWithRouter(<AccuracyView project={project} onSection={() => undefined} />);
    const waves = await screen.findByRole('region', { name: 'Estimate accuracy per wave' });
    expect(rowCells(waves, 'Wave 1')).toEqual([
      '2',
      '20',
      '30',
      '+50.0%',
      '50.0%',
      '0.0%',
      '0',
      '0',
    ]);
    expect(rowCells(waves, 'Wave 2')).toEqual([
      '3',
      '40',
      '129',
      '+222.5%',
      '6.7%',
      '100.0%',
      '2',
      '1',
    ]);
    expect(screen.getByText(/positive means the work took longer than planned/)).toBeVisible();
    expect(screen.getByText('Mean of |actual − planned| ÷ planned per task')).toBeVisible();
    expect(
      screen.getByText(
        /Estimates are improving: the mean absolute error per task fell from 50.0% in Wave 1 to 6.7% in Wave 2/,
      ),
    ).toBeInTheDocument();
    const factors = screen.getByRole('region', { name: 'Calibration factors per rule' });
    const a = rowCells(factors, 'R-A');
    expect(a.slice(0, 3)).toEqual(['× 1.5', '4', 'Calibrated']);
    expect(a[3]).toMatch(/median actual\/estimate 1.50/);
    expect(rowCells(factors, 'R-B')[2]).toBe('Not calibrated');
  });

  it('explains where actual effort comes from when there is none', async () => {
    const onSection = vi.fn();
    routes[`GET ${A}/projects/pr1/plan/estimate-accuracy`] = () =>
      jsonResponse(accuracy({ waves: [], trend: null, factors: {}, tasks_with_actuals: 0 }));
    renderWithRouter(<AccuracyView project={project} onSection={onSection} />);
    expect(await screen.findByText('No actual effort yet')).toBeInTheDocument();
    expect(screen.getByText(/Jira or Azure DevOps/)).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole('link', { name: 'Import actual effort under Baselines and exports' }),
    );
    expect(onSection).toHaveBeenCalledWith('baselines');
  });
});

// ---------------------------------------------------------------- Complexity Index

const PR = `${A}/programmes/p1`;
const MEASURES: [string, string, number][] = [
  ['tables', 'Tables', 0.5],
  ['code_objects', 'Code objects', 0.5],
];

function detail(over: Partial<ProgrammeDetail> = {}): ProgrammeDetail {
  return {
    id: 'p1',
    name: 'Fixture programme',
    description: '',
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
    waves: [
      { key: 'W1', name: 'Wave one', start: '2027-01-04', end: '2027-03-01' },
      { key: 'W2', name: 'Wave two', start: '2027-03-08', end: '2027-05-03' },
    ],
    customers: [{ id: 't1', name: 'Customer One', partner_id: null, segment: null }],
    scope: 'programme',
    can_manage: true,
    can_scan: true,
    ...over,
  };
}

function version(over: Partial<MciVersion>): MciVersion {
  return {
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
    ...over,
  };
}

function versions(over: Partial<MciVersions> = {}): MciVersions {
  return {
    versions: [
      version({
        number: 2,
        source: 'recalibration',
        after_wave: 'W1',
        weights: { tables: 0.3, code_objects: 0.7 },
        basis: {
          samples: 4,
          blend: 0.2857,
          fit: { correlation_before: 0.81, correlation_after: 0.97 },
        },
        reason: 'Wave 1 actual effort is in for all four customers.',
        created_at: '2026-11-19T09:00:00Z',
      }),
      version({}),
    ],
    current_version: 2,
    current: {
      weights: { tables: 0.3, code_objects: 0.7 },
      ranges: { tables: [50, 1500], code_objects: [0, 800] },
      bands: { simple: 35, medium: 65 },
    },
    contracts: [
      {
        customer_id: 't1',
        customer: 'Customer One',
        band: 'simple',
        score: 12.5,
        weights_version: 1,
        reference: 'Order PO-1001',
        contracted_by: 'Fixture Owner',
        contracted_at: '2026-11-18T10:00:00Z',
      },
    ],
    can_manage: true,
    ...over,
  };
}

function proposal(over: Partial<Recalibration> = {}): Recalibration {
  return {
    applied: false,
    after_wave: 'W1',
    waves_included: ['W1'],
    samples: 4,
    skipped: { not_in_included_waves: 1, no_scan: 0, no_actual_effort: 2, unreachable: 0 },
    current_version: 2,
    current_weights: { tables: 0.3, code_objects: 0.7 },
    min_samples: 3,
    plan_number: 3,
    can_apply: true,
    reason: null,
    fitted_weights: { tables: 0, code_objects: 1 },
    proposed_weights: { tables: 0.2143, code_objects: 0.7857 },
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
      {
        customer_id: 't2',
        customer: 'Customer Two',
        from: 'medium',
        to: 'complex',
        score_from: 60,
        score_to: 70.2,
        contracted: false,
      },
    ],
    customers_used: ['t1', 't2', 't3', 't4'],
    method:
      'Non-negative least squares of actual hours on the normalised measures (free intercept), weights scaled to add up to 1, then blended with the current weights by n ÷ (n + 10).',
    ...over,
  };
}

describe('Complexity Index model', () => {
  it('words weight changes and checks the contract reference', () => {
    expect(weightChange(0.5, 0.3)).toBe('−0.2000');
    expect(weightChange(0.3, 0.3)).toBe('No change');
    expect(weightChange(undefined, 0.3)).toBe('—');
    expect(contractReferenceError('PO')).toMatch(/at least 3 characters/);
    expect(contractReferenceError('PO-1')).toBeUndefined();
  });
});

describe('Complexity Index versions and recalibration', () => {
  it('lists versions newest first with what changed, and the contracted bands', async () => {
    routes[`GET ${PR}`] = () => jsonResponse(detail());
    routes[`GET ${PR}/mci/versions`] = () => jsonResponse(versions());
    renderWithRouter(<ProgrammePage programmeId="p1" search={{ section: 'index' }} />);
    const history = await screen.findByRole('region', { name: 'Version history' });
    const rows = within(history).getAllByRole('row');
    expect(rows[1]).toHaveTextContent('Version 2');
    expect(rows[1]).toHaveTextContent('Current');
    expect(rows[1]).toHaveTextContent('Recalibration');
    expect(rows[1]).toHaveTextContent('Wave 1 actual effort is in for all four customers.');
    expect(rows[1]).toHaveTextContent('Actual effort up to Wave one');
    expect(rows[1]).toHaveTextContent('4 customer(s) in the fit');
    expect(rows[1]).toHaveTextContent('0.810 → 0.970');
    expect(rows[2]).toHaveTextContent('Starting assumptions');
    const weights = screen.getByRole('region', { name: 'Weights by version' });
    expect(rowCells(weights, 'Tables')).toEqual(['0.3000−0.2000 from v1', '0.5000']);
    expect(rowCells(weights, 'Code objects')).toEqual(['0.7000+0.2000 from v1', '0.5000']);
    const contracts = screen.getByRole('region', { name: 'Contracted customers' });
    expect(rowCells(contracts, 'Customer One').slice(0, 4)).toEqual([
      'Simple',
      '12.5',
      '1',
      'Order PO-1001',
    ]);
  });

  it('says the starting assumptions apply while no version is stored', async () => {
    routes[`GET ${PR}`] = () => jsonResponse(detail({ can_manage: false }));
    routes[`GET ${PR}/mci/versions`] = () =>
      jsonResponse(
        versions({
          versions: [],
          current_version: null,
          current: {
            weights: { tables: 0.5, code_objects: 0.5 },
            ranges: { tables: [50, 1500], code_objects: [0, 800] },
            bands: { simple: 35, medium: 65 },
          },
          contracts: [],
          can_manage: false,
        }),
      );
    renderWithRouter(<ProgrammePage programmeId="p1" search={{ section: 'index' }} />);
    expect(await screen.findByText('No version stored yet')).toBeInTheDocument();
    expect(rowCells(screen.getByRole('region', { name: 'Current weights' }), 'Tables')).toEqual([
      '0.5000',
    ]);
    expect(screen.queryByRole('heading', { name: 'Recalibrate from actual effort' })).toBeNull();
    expect(screen.getByText('No contracted bands')).toBeInTheDocument();
  });

  it('previews a recalibration, then applies it with a reason', async () => {
    let applied = false;
    routes[`GET ${PR}`] = () => jsonResponse(detail());
    routes[`GET ${PR}/mci/versions`] = () => jsonResponse(versions());
    routes[`POST ${PR}/mci/recalibration`] = (init) => {
      const b = JSON.parse(init?.body as string) as { apply: boolean };
      if (!b.apply) return jsonResponse(proposal());
      applied = true;
      return jsonResponse(
        proposal({ applied: true, version: version({ number: 3, source: 'recalibration' }) }),
      );
    };
    renderWithRouter(<ProgrammePage programmeId="p1" search={{ section: 'index' }} />);
    await screen.findByRole('region', { name: 'Version history' });
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(screen.getByText('Choose the wave whose actual effort informs the fit.')).toBeVisible();
    expect(calls('POST', `${PR}/mci/recalibration`)).toBe(0);
    await userEvent.click(screen.getByRole('combobox', { name: /Use actual effort up to/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'Wave one (W1)' }));
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    const weights = await screen.findByRole('region', { name: 'Proposed weights' });
    expect(bodyOf('POST', `${PR}/mci/recalibration`)).toEqual({ after_wave: 'W1', apply: false });
    expect(rowCells(weights, 'Code objects')).toEqual(['0.7000', '1.0000', '0.7857', '+0.0857']);
    expect(screen.getByText('4 (at least 3 needed)')).toBeInTheDocument();
    expect(screen.getByText('No actual effort imported: 2')).toBeInTheDocument();
    expect(screen.getByText(/0.810 now, 0.970 with the proposal/)).toBeInTheDocument();
    expect(screen.getByText(/Non-negative least squares/)).toBeInTheDocument();
    const bands = screen.getByRole('region', { name: 'Band changes' });
    expect(rowCells(bands, 'Customer One')[1]).toBe('Kept: contracted');
    expect(rowCells(bands, 'Customer Two')).toEqual(['Medium', 'Complex', '60 → 70.2']);

    await userEvent.type(
      screen.getByRole('textbox', { name: /Reason for the new weights/ }),
      'Short',
    );
    await userEvent.click(screen.getByRole('button', { name: 'Apply as version 3' }));
    expect(screen.getByText(/at least 10 characters \(5 so far\)/)).toBeInTheDocument();
    expect(applied).toBe(false);
    await userEvent.type(
      screen.getByRole('textbox', { name: /Reason for the new weights/ }),
      ' of it: wave one actuals are in.',
    );
    await userEvent.click(screen.getByRole('button', { name: 'Apply as version 3' }));
    expect(await screen.findByText('Version 3 stored')).toBeInTheDocument();
    expect(bodyOf('POST', `${PR}/mci/recalibration`)).toEqual({
      after_wave: 'W1',
      apply: true,
      reason: 'Short of it: wave one actuals are in.',
    });
    await waitFor(() => expect(calls('GET', `${PR}/mci/versions`)).toBe(2));
  });

  it('shows why a proposal cannot be applied', async () => {
    routes[`GET ${PR}`] = () => jsonResponse(detail());
    routes[`GET ${PR}/mci/versions`] = () => jsonResponse(versions());
    routes[`POST ${PR}/mci/recalibration`] = () =>
      jsonResponse(
        proposal({
          after_wave: 'W2',
          waves_included: ['W1', 'W2'],
          samples: 1,
          can_apply: false,
          reason: '1 customer(s) in these waves have a scan and actual effort; 3 are needed.',
          fitted_weights: undefined,
          proposed_weights: undefined,
          band_changes: undefined,
        }),
      );
    renderWithRouter(<ProgrammePage programmeId="p1" search={{ section: 'index' }} />);
    await screen.findByRole('region', { name: 'Version history' });
    await userEvent.click(screen.getByRole('combobox', { name: /Use actual effort up to/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'Wave two (W2)' }));
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(/1 customer\(s\) in these waves have a scan and actual effort/),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Apply as version/ })).toBeNull();
  });
});

describe('Fleet: contracted bands', () => {
  function fleet(): Fleet {
    return {
      customers: [
        {
          customer_id: 't1',
          customer: 'Customer One',
          segment: null,
          partner_id: null,
          consent: true,
          scan: null,
          index: {
            band: 'simple',
            score: 12.5,
            contracted: true,
            weights_version: 1,
            contract_reference: 'Order PO-1001',
            contracted_at: '2026-11-18T10:00:00Z',
          },
        },
        {
          customer_id: 't2',
          customer: 'Customer Two',
          segment: null,
          partner_id: null,
          consent: true,
          scan: null,
          index: {
            band: 'medium',
            score: 42.5,
            contracted: false,
            weights_version: 2,
            contract_reference: null,
            contracted_at: null,
          },
        },
      ],
      segments: [],
      scope: 'programme',
      weights_version: 2,
    };
  }

  it('shows the band from the index, marks contracts and contracts a band', async () => {
    routes[`GET ${PR}`] = () => jsonResponse(detail());
    routes[`GET ${PR}/fleet`] = () => jsonResponse(fleet());
    routes[`POST ${PR}/customers/t2/band-contract`] = () =>
      jsonResponse(
        {
          customer_id: 't2',
          band: 'medium',
          score: 42.5,
          weights_version: 2,
          reference: 'Order PO-2002',
        },
        201,
      );
    renderWithRouter(<ProgrammePage programmeId="p1" search={{ section: 'fleet' }} />);
    const table = await screen.findByRole('region', { name: 'Fleet customers' });
    expect(screen.getByText(/scored with weights version 2/)).toBeInTheDocument();
    const one = rowCells(table, 'Customer One')[3];
    expect(one).toMatch(/Simple12.5Contracted/);
    expect(one).toMatch(/Contract Order PO-1001, weights version 1/);
    expect(rowCells(table, 'Customer Two')[3]).toMatch(/Medium42.5Weights version 2/);
    expect(screen.queryByRole('button', { name: 'Contract band of Customer One…' })).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Contract band of Customer Two…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Contract band: Customer Two' });
    expect(dialog).toHaveTextContent(/as Medium, score 42.5, with weights version 2/);
    expect(dialog).toHaveTextContent(/The band then never changes/);
    await userEvent.type(within(dialog).getByRole('textbox', { name: /reference/ }), 'PO');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Contract band' }));
    expect(within(dialog).getByText(/at least 3 characters/)).toBeInTheDocument();
    expect(calls('POST', `${PR}/customers/t2/band-contract`)).toBe(0);
    await userEvent.clear(within(dialog).getByRole('textbox', { name: /reference/ }));
    await userEvent.type(
      within(dialog).getByRole('textbox', { name: /reference/ }),
      'Order PO-2002',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Contract band' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(bodyOf('POST', `${PR}/customers/t2/band-contract`)).toEqual({
      reference: 'Order PO-2002',
    });
    await waitFor(() => expect(calls('GET', `${PR}/fleet`)).toBe(2));
  });

  it('offers no contract action to someone who is not the programme owner', async () => {
    routes[`GET ${PR}`] = () => jsonResponse(detail({ can_manage: false }));
    routes[`GET ${PR}/fleet`] = () => jsonResponse(fleet());
    renderWithRouter(<ProgrammePage programmeId="p1" search={{ section: 'fleet' }} />);
    await screen.findByRole('region', { name: 'Fleet customers' });
    expect(screen.queryByRole('button', { name: /Contract band/ })).toBeNull();
  });
});
