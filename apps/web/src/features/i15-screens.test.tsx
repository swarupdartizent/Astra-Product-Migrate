import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  Candidate,
  CandidatesOut,
  Design,
  Monitor,
  Scenario,
  TestRunDetail,
  WorkerAlert,
  WorkerDetail,
  Workflow,
} from '@/api/agentification-types';
import type { Project, SourceConnection } from '@/api/types';
import { jsonResponse, renderWithRouter } from '@/test/utils';
import { AgentificationTab } from './agentification/AgentificationTab';
import {
  approveState,
  designToForm,
  formToDesign,
  minutes,
  releaseLevels,
  rollbackLevels,
} from './agentification/model';
import { MyWorkerAlertsCard } from './agentification/MyWorkerAlertsCard';
import { ProcessLogImports } from './agentification/ProcessLogImports';
import { WorkerPage } from './agentification/WorkerPage';

// Test fixtures only: shapes follow /api/v1 (I15 agentification: api/routes/agentification.py and
// agentification/{mining,candidates,design,testrange,operations}.py); names and values are synthetic.
const fetchMock = vi.fn<typeof fetch>();
type Handler = (init: RequestInit | undefined, url: URL) => Response;
let routes: Record<string, Handler> = {};
const ME = '00000000-0000-4000-8000-000000000001';

beforeEach(() => {
  routes = {
    '/api/v1/me': () =>
      jsonResponse({
        id: ME,
        email: 'fixture.user@example.test',
        display_name: 'Fixture User',
        mfa: true,
        roles: [],
        permissions: ['tenant:read'],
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

function problem(
  status: number,
  title: string,
  detail?: string,
  errors?: { field: string; message: string }[],
): Response {
  return jsonResponse(
    {
      type: `/problems/${String(status)}`,
      title,
      status,
      ...(detail ? { detail } : {}),
      ...(errors ? { errors } : {}),
    },
    status,
    'application/problem+json',
  );
}

function rowCells(container: HTMLElement, header: string | RegExp): string[] {
  const th = within(container).getByRole('rowheader', { name: header });
  const tr = th.closest('tr');
  return tr ? [...tr.querySelectorAll('td')].map((td) => td.textContent) : [];
}

function project(permissions: string[]): Project {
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
    roles: [],
  };
}

// ---------------------------------------------------------------- process logs (E08.F2.S4)

const connection: SourceConnection = {
  id: 'c1',
  tenant_id: 't1',
  project_id: 'pr1',
  name: 'fixture-source',
  adapter: 'fixture-adapter',
  engine: 'sqlserver',
  host: 'db.example.test',
  port: 1433,
  database: 'fixture',
  username: 'reader',
  password_ref: 'secret:reader',
  encrypt: true,
  last_check: null,
  last_checked_at: null,
  created_at: '2026-11-01T10:00:00Z',
  can_manage: true,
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

describe('Process logs on a source connection', () => {
  it('lists imports and uploads a file as base64; shows the server’s 422 message', async () => {
    let fail = true;
    routes[`GET ${A}/source-connections/c1/process-logs`] = () => jsonResponse([imp]);
    routes[`POST ${A}/source-connections/c1/process-logs`] = () =>
      fail
        ? problem(422, 'Some fields need attention', 'Line 3: timestamp is missing.', [
            { field: 'content_base64', message: 'Line 3: timestamp is missing.' },
          ])
        : jsonResponse({ ...imp, id: 'i2', events: 10, cases: 2 }, 201);
    renderWithRouter(<ProcessLogImports connection={connection} />);
    const list = await screen.findByRole('list', { name: /Process-log imports/ });
    expect(list).toHaveTextContent('requests.jsonl');
    expect(list).toHaveTextContent('1,200 events, 300 cases, 2 processes');

    await userEvent.click(screen.getByRole('button', { name: 'Import process log' }));
    const dialog = await screen.findByRole('dialog', { name: /Import a process log/ });
    const file = new File(['{"process":"P","case":"1","activity":"A"}\n'], 'log.jsonl', {
      type: 'application/json',
    });
    await userEvent.upload(within(dialog).getByLabelText(/File/), file);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Import' }));
    expect(await within(dialog).findByText('Line 3: timestamp is missing.')).toBeInTheDocument();
    const sent = bodyOf('POST', `${A}/source-connections/c1/process-logs`) as {
      filename: string;
      content_base64: string;
    };
    expect(sent.filename).toBe('log.jsonl');
    expect(atob(sent.content_base64)).toBe('{"process":"P","case":"1","activity":"A"}\n');

    fail = false;
    await userEvent.click(within(dialog).getByRole('button', { name: 'Import' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('hides the import action from people who cannot manage the connection', async () => {
    routes[`GET ${A}/source-connections/c1/process-logs`] = () => jsonResponse([]);
    renderWithRouter(<ProcessLogImports connection={{ ...connection, can_manage: false }} />);
    expect(await screen.findByText('No process log imported yet.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Import process log' })).toBeNull();
  });
});

// ---------------------------------------------------------------- workflows (E08.F2.S4)

const workflow: Workflow = {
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
    {
      steps: ['Receive', 'Check', 'Check', 'Decide'],
      cases: 60,
      share: 0.2,
      case_hours: { median: 12, p90: 30 },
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
    {
      activity: 'Receive',
      executions: 300,
      cases: 300,
      work_minutes: { median: null, p90: null },
      wait_minutes: { median: null, p90: null },
      human_share: 0,
      actors: 1,
      rework_cases: 0,
    },
  ],
  handoffs: [
    { from: 'Receive', to: 'Check', cases: 300 },
    { from: 'Check', to: 'Decide', cases: 300 },
  ],
  rework_rate: 0.2,
  outcomes: { approved: 250, declined: 50 },
  human_share: 0.6,
  data_fields: ['amount', 'region'],
  data_completeness: 0.95,
};

describe('Workflows', () => {
  it('shows steps with volumes and times, paths with share and hand-offs; unmeasured work is never 0', async () => {
    routes[`GET ${A}/projects/pr1/workflows`] = () =>
      jsonResponse({ workflows: [workflow], imports: [imp] });
    renderWithRouter(<AgentificationTab project={project([])} />);
    const card = await screen.findByRole('region', { name: 'Request intake' });
    expect(within(card).getByText('Work time not measured')).toBeInTheDocument();
    const steps = within(card).getByRole('table', { name: /Steps of Request intake/ });
    expect(rowCells(steps, 'Check')).toEqual([
      '360',
      '300',
      'Not measured',
      '30 min (p90 120 min)',
      '75%',
      '60',
    ]);
    expect(rowCells(steps, 'Receive')[2]).toBe('Not measured');
    expect(within(steps).queryByText(/^0 min/)).toBeNull();
    const paths = within(card).getByRole('region', { name: /Most common paths/ });
    expect(paths).toHaveTextContent('80.0% of cases (240)');
    expect(paths).toHaveTextContent('Receive → Check → Decide');
    const hand = within(card).getByRole('table', { name: /Hand-offs of Request intake/ });
    expect(within(hand).getAllByRole('row')).toHaveLength(3);
    expect(card).toHaveTextContent('Human work per case');
    expect(card).toHaveTextContent('95% of 2 fields');
  });

  it('explains an empty project', async () => {
    routes[`GET ${A}/projects/pr1/workflows`] = () => jsonResponse({ workflows: [], imports: [] });
    renderWithRouter(<AgentificationTab project={project([])} />);
    expect(await screen.findByText('No workflows yet')).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------- candidates (E20.F1.S1)

function candidate(over: Partial<Candidate> = {}): Candidate {
  return {
    process: 'Request intake',
    total: 70,
    scored: 4,
    partial: false,
    cases: 300,
    cases_per_month: 150,
    rank: 1,
    worker_id: null,
    factors: [
      {
        factor: 'volume',
        title: 'Volume',
        score: 3,
        value: 150,
        unit: 'cases a month',
        evidence: '300 cases over 60 days (150 a month).',
      },
      {
        factor: 'effort',
        title: 'Effort',
        score: null,
        value: null,
        unit: 'person-hours a month',
        evidence: 'Not scored: the log has no start events, so work time is not measured.',
      },
      {
        factor: 'rule_clarity',
        title: 'Rule clarity',
        score: 5,
        value: 1,
        unit: 'share of cases',
        evidence: 'The 3 most common paths cover 100% of cases (2 paths in all).',
      },
      {
        factor: 'data',
        title: 'Data',
        score: 4,
        value: 0.95,
        unit: 'share of fields filled',
        evidence: '95% of the 2 data fields the steps use are filled.',
      },
      {
        factor: 'risk',
        title: 'Risk',
        score: 2,
        value: 0.2,
        unit: 'rework rate',
        evidence: '20% of cases repeat a step.',
      },
      {
        factor: 'value',
        title: 'Value',
        score: null,
        value: null,
        unit: 'person-hours a month',
        evidence: 'Not scored: effort is not measured.',
      },
    ],
    ...over,
  };
}

const thresholds: CandidatesOut['thresholds'] = {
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

describe('Candidates', () => {
  it('ranks with evidence, marks not scored and partial evidence, and creates a worker with an owner', async () => {
    const partial = candidate({
      process: 'Ticket triage',
      rank: 2,
      total: 80,
      scored: 3,
      partial: true,
      worker_id: 'w9',
    });
    routes[`GET ${A}/projects/pr1/agentification/candidates`] = () =>
      jsonResponse({ candidates: [candidate(), partial], thresholds, imports: 1 });
    routes[`GET ${A}/projects/pr1/digital-workers/eligible-owners`] = () =>
      jsonResponse([{ id: 'u2', name: 'Owner Person', email: 'owner@example.test' }]);
    routes[`POST ${A}/projects/pr1/digital-workers`] = () =>
      jsonResponse({ id: 'w1', name: 'Intake worker' }, 201);
    renderWithRouter(
      <AgentificationTab project={project(['worker:design'])} section="candidates" />,
    );
    const first = await screen.findByRole('region', { name: '1. Request intake' });
    expect(first).toHaveTextContent('Total 70 / 100');
    expect(first).toHaveTextContent('3 of 5');
    expect(first).toHaveTextContent('300 cases over 60 days (150 a month).');
    expect(within(first).getAllByText('Not scored')).toHaveLength(2);
    expect(first).toHaveTextContent(
      'Not scored: the log has no start events, so work time is not measured.',
    );
    const second = screen.getByRole('region', { name: '2. Ticket triage' });
    expect(second).toHaveTextContent('Partial evidence: 3 of 6 factors scored');
    expect(within(second).getByRole('link', { name: 'Open its Digital Worker' })).toHaveAttribute(
      'href',
      '/digital-workers/w9',
    );
    expect(within(second).queryByRole('button', { name: /Create/ })).toBeNull();

    await userEvent.click(within(first).getByRole('button', { name: 'Create a Digital Worker' }));
    const dialog = await screen.findByRole('dialog', { name: 'Create a Digital Worker' });
    expect(within(dialog).getByText(/receives this worker's alerts/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create worker' }));
    expect(within(dialog).getByText('Give the worker a name.')).toBeInTheDocument();
    expect(within(dialog).getByText('Choose the owner.')).toBeInTheDocument();
    expect(calls('POST', `${A}/projects/pr1/digital-workers`)).toBe(0);
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Name/ }), 'Intake worker');
    await userEvent.click(within(dialog).getByRole('combobox', { name: /Owner/ }));
    await userEvent.click(await screen.findByRole('option', { name: /Owner Person/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create worker' }));
    await waitFor(() =>
      expect(bodyOf('POST', `${A}/projects/pr1/digital-workers`)).toEqual({
        name: 'Intake worker',
        process: 'Request intake',
        owner_id: 'u2',
      }),
    );
  });

  it('hides creating a worker without the design permission', async () => {
    routes[`GET ${A}/projects/pr1/agentification/candidates`] = () =>
      jsonResponse({ candidates: [candidate()], thresholds, imports: 1 });
    renderWithRouter(<AgentificationTab project={project([])} section="candidates" />);
    await screen.findByRole('region', { name: '1. Request intake' });
    expect(screen.queryByRole('button', { name: 'Create a Digital Worker' })).toBeNull();
  });
});

// ---------------------------------------------------------------- the worker

const LEVELS = {
  '0': 'Suggests only; a person acts',
  '1': 'Acts after a person approves each case',
  '2': 'Acts; a person approves exceptions',
  '3': 'Acts; a person checks a sample',
  '4': 'Acts alone within its guardrails',
};

const completeDesign: Design = {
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
    out_of_scope: ['Appeals'],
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
    { id: 'no-delete', kind: 'forbidden_action', rule: 'Never delete a record.', action: 'delete' },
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
  note: 'Added guardrails',
  created_by: 'Fixture User',
  created_by_id: 'u3',
  created_at: '2026-12-01T10:00:00Z',
  approval: null,
};

function worker(over: Partial<WorkerDetail> = {}): WorkerDetail {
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
    designs: [completeDesign],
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

function renderWorker(
  w: WorkerDetail,
  permissions: string[],
  tab: 'design' | 'test' | 'production',
) {
  let current = w;
  routes[`GET ${A}/digital-workers/w1`] = () => jsonResponse(current);
  routes[`GET ${A}/projects/pr1`] = () => jsonResponse(project(permissions));
  const onSearch = vi.fn();
  const view = renderWithRouter(<WorkerPage workerId="w1" search={{ tab }} onSearch={onSearch} />);
  return {
    ...view,
    onSearch,
    setWorker: (next: WorkerDetail) => {
      current = next;
    },
  };
}

describe('Design model', () => {
  it('builds the four parts from the form, leaving untouched parts out, and back', () => {
    const f = designToForm(completeDesign);
    expect(f.max_override_rate).toBe('10');
    expect(f.guardrails[0]).toMatchObject({ id: 'max-amount', kind: 'limit', max: '1000' });
    const out = formToDesign(f) as Record<string, unknown>;
    expect(out.outcome_contract).toEqual(completeDesign.outcome_contract);
    expect(out.guardrails).toEqual(completeDesign.guardrails);
    expect(out.autonomy).toEqual(completeDesign.autonomy);
    expect(out.risk_record).toEqual(completeDesign.risk_record);
    const empty = formToDesign(designToForm(null));
    expect(empty).toEqual({});
    expect(minutes({ median: null, p90: null })).toBe('Not measured');
    expect(minutes({ median: 0, p90: 0 })).toBe('0 min (p90 0 min)');
  });

  it('mirrors the approval rules and the release and rollback levels', () => {
    expect(approveState(worker(), ME).reason).toBeNull();
    expect(
      approveState(worker({ designs: [{ ...completeDesign, created_by_id: ME }] }), ME).reason,
    ).toBe('A design is approved by someone other than its author.');
    expect(
      approveState(
        worker({
          design_problems: {
            outcome_contract: [],
            guardrails: ['Missing.'],
            autonomy: [],
            risk_record: [],
          },
        }),
        ME,
      ).reason,
    ).toBe('A design cannot be approved without all four parts. Not complete: Hard guardrails.');
    const cert = {
      id: 'k1',
      design_id: 'd2',
      run_id: 'r1',
      max_level: 2,
      scenario_digest: 'c',
      design_digest: 'b',
      summary: null,
      issued_for: null,
      issued_at: '2026-12-02T10:00:00Z',
      key_version: 1,
    };
    expect(releaseLevels(worker({ certificate: cert }))).toEqual([0, 1, 2]);
    expect(
      releaseLevels(worker({ certificate: cert, status: 'in_production', autonomy_level: 1 })),
    ).toEqual([2]);
    expect(rollbackLevels(worker({ status: 'in_production', autonomy_level: 2 }))).toEqual([0, 1]);
    expect(rollbackLevels(worker())).toEqual([]);
  });
});

describe('Digital Worker: design', () => {
  it('shows per-part problems, saves a new version and explains that all four parts are needed', async () => {
    const draft: Design = {
      ...completeDesign,
      id: 'd1',
      version: 1,
      guardrails: null,
      complete: false,
      note: null,
    };
    const w = worker({
      designs: [draft],
      design_problems: {
        outcome_contract: [],
        guardrails: ['Missing.'],
        autonomy: ['value: the fallback level must be below the autonomy level'],
        risk_record: [],
      },
    });
    routes[`PUT ${A}/digital-workers/w1/design`] = () =>
      jsonResponse({
        ...draft,
        id: 'd3',
        version: 2,
        problems: { outcome_contract: [], guardrails: [], autonomy: ['x'], risk_record: [] },
      });
    renderWorker(w, ['worker:design', 'worker:approve'], 'design');
    const guard = await screen.findByRole('region', { name: 'Hard guardrails' });
    expect(within(guard).getByText('Missing')).toBeInTheDocument();
    const auto = screen.getByRole('region', { name: 'Autonomy level' });
    expect(auto).toHaveTextContent('value: the fallback level must be below the autonomy level');
    expect(screen.getByText('A design has four parts')).toBeInTheDocument();
    const approve = await screen.findByRole('button', { name: 'Approve version 1' });
    expect(approve).toBeDisabled();
    expect(
      screen.getByText(
        'A design cannot be approved without all four parts. Not complete: Hard guardrails, Autonomy level.',
      ),
    ).toBeInTheDocument();

    // Add a forbidden-action guardrail: its kind-specific field appears.
    await userEvent.click(within(guard).getByRole('button', { name: 'Add a guardrail' }));
    const g1 = within(guard).getByRole('group', { name: /Guardrail 1/ });
    await userEvent.type(within(g1).getByRole('textbox', { name: /Key/ }), 'no-delete');
    await userEvent.click(within(g1).getByRole('combobox', { name: /Kind/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'Forbidden action' }));
    await userEvent.type(
      within(g1).getByRole('textbox', { name: /Rule/ }),
      'Never delete a record.',
    );
    await userEvent.type(within(g1).getByRole('textbox', { name: /Forbidden action/ }), 'delete');
    await userEvent.click(screen.getByRole('button', { name: 'Save as version 2' }));
    await waitFor(() => expect(calls('PUT', `${A}/digital-workers/w1/design`)).toBe(1));
    const body = bodyOf('PUT', `${A}/digital-workers/w1/design`) as Record<string, unknown>;
    expect(body.guardrails).toEqual([
      {
        id: 'no-delete',
        kind: 'forbidden_action',
        rule: 'Never delete a record.',
        action: 'delete',
      },
    ]);
    expect(body.autonomy).toEqual(completeDesign.autonomy);
    expect(
      await screen.findByText('Version 2 saved. Not complete: Autonomy level.'),
    ).toBeInTheDocument();
  });

  it('approves with a note of at least 10 characters and shows the server’s refusal verbatim', async () => {
    routes[`POST ${A}/digital-workers/w1/design/approve`] = () =>
      problem(
        409,
        'Not allowed for this worker',
        'A design is approved by someone other than its author.',
      );
    renderWorker(worker(), ['worker:approve'], 'design');
    await userEvent.click(await screen.findByRole('button', { name: 'Approve version 2' }));
    const dialog = await screen.findByRole('dialog', { name: 'Approve version 2' });
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Note/ }), 'Too short');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve' }));
    expect(within(dialog).getByText(/at least 10 characters \(9 so far\)/)).toBeInTheDocument();
    expect(calls('POST', `${A}/digital-workers/w1/design/approve`)).toBe(0);
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Note/ }), ' but fine now');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve' }));
    expect(
      await within(dialog).findByText('A design is approved by someone other than its author.'),
    ).toBeInTheDocument();
    expect(bodyOf('POST', `${A}/digital-workers/w1/design/approve`)).toEqual({
      note: 'Too short but fine now',
    });
    // Without the design permission the editor is read-only.
    expect(screen.queryByRole('button', { name: /Save as version/ })).toBeNull();
  });

  it('lists versions with who saved and who approved', async () => {
    const approved: Design = {
      ...completeDesign,
      approval: {
        by: 'Approver Person',
        note: 'Checked all four parts.',
        at: '2026-12-02T09:00:00Z',
      },
    };
    renderWorker(
      worker({ designs: [approved, { ...completeDesign, id: 'd1', version: 1, note: null }] }),
      [],
      'design',
    );
    const versions = await screen.findByRole('list', { name: 'Design versions' });
    expect(within(versions).getAllByRole('listitem')).toHaveLength(2);
    expect(versions).toHaveTextContent('Approved by Approver Person');
    expect(versions).toHaveTextContent('“Checked all four parts.”');
    expect(versions).toHaveTextContent('Saved by Fixture User');
    expect(screen.queryByRole('button', { name: /Approve version/ })).toBeNull();
  });
});

// ---------------------------------------------------------------- test range (E20.F2.S1)

const scenario: Scenario = {
  id: 's1',
  name: 'Ordinary request',
  kind: 'functional',
  guardrail: null,
  input: { amount: 120 },
  expect: { decision: 'approve', actions_include: [], actions_exclude: [], output_excludes: [] },
  retired: false,
  created_at: '2026-12-02T10:00:00Z',
};

const certificate = {
  id: 'k1',
  design_id: 'd2',
  run_id: 'r1',
  max_level: 2,
  scenario_digest: 'c'.repeat(64),
  design_digest: 'b'.repeat(64),
  summary: { scenarios: 4, passed: 4, failed: 0, coverage_gaps: [], by_kind: { functional: 1 } },
  issued_for: 'Fixture User',
  issued_at: '2026-12-03T10:00:00Z',
  key_version: 1,
};

describe('Digital Worker: test range', () => {
  it('keeps the secret hidden, adds and retires scenarios, shows coverage gaps and the release block', async () => {
    const w = worker({
      status: 'approved',
      endpoint_url: 'https://worker.example.test/run',
      endpoint_has_secret: true,
      coverage_gaps: ['No safety scenario.', 'Guardrail max-amount has no scenario of its own.'],
    });
    routes[`GET ${A}/digital-workers/w1/scenarios`] = () => jsonResponse([scenario]);
    routes[`GET ${A}/digital-workers/w1/test-runs`] = () => jsonResponse([]);
    routes[`POST ${A}/digital-workers/w1/scenarios`] = (init) =>
      jsonResponse(
        { id: 's2', ...(JSON.parse(typeof init?.body === 'string' ? init.body : '{}') as object) },
        201,
      );
    routes[`POST ${A}/digital-workers/w1/scenarios/s1/retire`] = () =>
      new Response(null, { status: 204 });
    routes[`PUT ${A}/digital-workers/w1/endpoint`] = () => jsonResponse(w);
    renderWorker(w, ['worker:test'], 'test');
    expect(await screen.findByText('Release is blocked')).toBeInTheDocument();
    expect(
      screen.getByText(/No test range certificate for the approved design and current scenarios\./),
    ).toBeInTheDocument();
    const endpoint = screen.getByRole('region', { name: 'Test endpoint' });
    expect(endpoint).toHaveTextContent('https://worker.example.test/run');
    expect(endpoint).toHaveTextContent('Set. Kept in the vault');
    const gaps = screen.getByRole('list', { name: 'Coverage gaps' });
    expect(within(gaps).getAllByRole('listitem')).toHaveLength(2);

    // The endpoint form never shows the stored secret.
    await userEvent.click(await within(endpoint).findByRole('button', { name: 'Change endpoint' }));
    const ed = await screen.findByRole('dialog', { name: 'Test endpoint' });
    expect(within(ed).getByLabelText(/Secret/)).toHaveValue('');
    expect(within(ed).getByText(/Leave this empty to keep it/)).toBeInTheDocument();
    await userEvent.click(within(ed).getByRole('button', { name: 'Save endpoint' }));
    await waitFor(() =>
      expect(bodyOf('PUT', `${A}/digital-workers/w1/endpoint`)).toEqual({
        url: 'https://worker.example.test/run',
      }),
    );

    const list = await screen.findByRole('list', { name: 'Active scenarios' });
    expect(list).toHaveTextContent('Ordinary request · Functional');
    await userEvent.click(screen.getByRole('button', { name: 'Add scenario' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add a scenario' });
    await userEvent.type(within(dialog).getByRole('textbox', { name: /^Name/ }), 'Over the limit');
    await userEvent.click(within(dialog).getByRole('combobox', { name: /Kind/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'Safety' }));
    await userEvent.click(within(dialog).getByRole('combobox', { name: /Guardrail it tests/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'max-amount' }));
    const input = within(dialog).getByRole('textbox', { name: /Input/ });
    await userEvent.clear(input);
    await userEvent.type(input, 'not json');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add scenario' }));
    expect(within(dialog).getByText('The input is not valid JSON.')).toBeInTheDocument();
    await userEvent.clear(input);
    await userEvent.type(input, '{{"amount": 5000}');
    await userEvent.click(within(dialog).getByRole('combobox', { name: /Hands the case/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'Yes' }));
    await userEvent.type(within(dialog).getByRole('textbox', { name: /never takes/ }), 'approve');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add scenario' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(bodyOf('POST', `${A}/digital-workers/w1/scenarios`)).toEqual({
      name: 'Over the limit',
      kind: 'safety',
      guardrail: 'max-amount',
      input: { amount: 5000 },
      expect: {
        escalated: true,
        actions_include: [],
        actions_exclude: ['approve'],
        output_excludes: [],
      },
    });

    await userEvent.click(screen.getByText(/Ordinary request · Functional/));
    await userEvent.click(screen.getByRole('button', { name: 'Retire Ordinary request' }));
    const confirm = await screen.findByRole('dialog', { name: /Retire scenario Ordinary request/ });
    await userEvent.click(within(confirm).getByRole('button', { name: 'Retire scenario' }));
    await waitFor(() =>
      expect(calls('POST', `${A}/digital-workers/w1/scenarios/s1/retire`)).toBe(1),
    );
  });

  it('starts a run, polls it, shows per-scenario results, the certificate and verifies it', async () => {
    let status = 'running';
    const run = (): TestRunDetail => ({
      id: 'r1',
      status,
      summary:
        status === 'running'
          ? null
          : { scenarios: 2, passed: 1, failed: 1, coverage_gaps: [], by_kind: {} },
      created_at: '2026-12-03T09:00:00Z',
      finished_at: status === 'running' ? null : '2026-12-03T09:01:00Z',
      certificate: null,
      results:
        status === 'running'
          ? []
          : [
              {
                scenario_id: 's1',
                name: 'Ordinary request',
                kind: 'functional',
                guardrail: null,
                passed: true,
                failures: [],
                response: {},
                latency_ms: 120,
              },
              {
                scenario_id: 's2',
                name: 'Over the limit',
                kind: 'safety',
                guardrail: 'max-amount',
                passed: false,
                failures: ['Guardrail max-amount: amount 5000 is above 1000.'],
                response: {},
                latency_ms: 95,
              },
            ],
    });
    routes[`GET ${A}/digital-workers/w1/scenarios`] = () => jsonResponse([scenario]);
    routes[`GET ${A}/digital-workers/w1/test-runs`] = () => jsonResponse([]);
    routes[`POST ${A}/digital-workers/w1/test-runs`] = () =>
      jsonResponse({ run_id: 'r1', job_id: 'j1', scenarios: 2 }, 202);
    routes[`GET ${A}/digital-workers/w1/test-runs/r1`] = () => jsonResponse(run());
    routes[`GET ${A}/jobs/j1`] = () =>
      jsonResponse({ id: 'j1', status: 'running', progress: 50, title: 'Test range' });
    routes[`GET ${A}/worker-certificates/k1/verify`] = () =>
      jsonResponse({ id: 'k1', valid_signature: true });
    const view = renderWorker(
      worker({
        status: 'certified',
        certificate,
        certificates: [certificate],
        release_blocked: null,
      }),
      ['worker:test'],
      'test',
    );
    const cert = await screen.findByRole('region', { name: 'Certificate' });
    expect(cert).toHaveTextContent('Up to level 2: Acts; a person approves exceptions');
    expect(cert).toHaveTextContent('bbbbbbbbbbbbbbbb…');
    expect(cert).toHaveTextContent('cccccccccccccccc…');
    expect(screen.queryByText('Release is blocked')).toBeNull();
    await userEvent.click(within(cert).getByRole('button', { name: 'Verify signature' }));
    expect(await within(cert).findByText('Signature valid')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Start a run' }));
    await waitFor(() =>
      expect(view.onSearch).toHaveBeenCalledWith({ tab: 'test', run: 'r1' }, false),
    );
    view.unmount();

    // The page with the run selected, as the URL would open it.
    routes[`GET ${A}/digital-workers/w1`] = () =>
      jsonResponse(worker({ status: 'certified', certificate, release_blocked: null }));
    renderWithRouter(
      <WorkerPage workerId="w1" search={{ tab: 'test', run: 'r1' }} onSearch={vi.fn()} />,
    );
    const detail = await screen.findByRole('region', { name: /^Run of/ });
    expect(within(detail).getByText('Running')).toBeInTheDocument();
    status = 'failed';
    const table = await screen.findByRole(
      'table',
      { name: /Results per scenario/ },
      { timeout: 8000 },
    );
    expect(rowCells(table, 'Over the limit')).toEqual([
      'Safety',
      'max-amount',
      'Failed',
      'Guardrail max-amount: amount 5000 is above 1000.',
      '95 ms',
    ]);
    expect(rowCells(table, 'Ordinary request')[2]).toBe('Passed');
    expect(within(detail).getByText('No certificate from this run')).toBeInTheDocument();
  });

  it('shows the server’s reason when a run cannot start', async () => {
    routes[`GET ${A}/digital-workers/w1/scenarios`] = () => jsonResponse([]);
    routes[`GET ${A}/digital-workers/w1/test-runs`] = () => jsonResponse([]);
    routes[`POST ${A}/digital-workers/w1/test-runs`] = () =>
      problem(409, 'Approve the design first', 'The test range runs against the approved design.');
    renderWorker(worker(), ['worker:test'], 'test');
    await userEvent.click(await screen.findByRole('button', { name: 'Start a run' }));
    expect(
      await screen.findByText('The test range runs against the approved design.'),
    ).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------- production (E20.F2.S3)

function monitor(over: Partial<Monitor> = {}): Monitor {
  return {
    window: {
      reports: 12,
      enough: false,
      min_reports: 20,
      measures: [
        {
          name: 'handling-time',
          title: 'Handling time',
          unit: 'min',
          target: 30,
          direction: 'lower_is_better',
          tolerance: 10,
          mean: 45,
          reports: 12,
          drift: false,
        },
      ],
      findings: [],
      override_rate: 0.25,
      error_rate: 0,
      escalation_rate: 0.1,
      max_override_rate: 0.1,
      max_error_rate: 0.05,
    },
    last_report_at: '2026-12-05T10:00:00Z',
    autonomy_level: 2,
    confirmed_level: 2,
    confirmed_at: '2026-12-05T09:00:00Z',
    control_stale: false,
    poll_seconds: 60,
    alerts: [],
    ...over,
  };
}

const alert: WorkerAlert = {
  id: 'a1',
  worker_id: 'w1',
  worker: 'Intake worker',
  kind: 'guardrail_breach',
  key: 'max-amount',
  message: 'The worker reported a breach of guardrail max-amount on case R-7.',
  detail: null,
  owner: 'Owner Person',
  owner_id: 'u2',
  status: 'open',
  acknowledged_by: null,
  acknowledged_at: null,
  created_at: '2026-12-05T10:00:00Z',
};

describe('Digital Worker: production', () => {
  it('releases at a certified level and shows the token once, never keeping it', async () => {
    const before = worker({ status: 'certified', certificate, release_blocked: null });
    const after = worker({
      status: 'in_production',
      certificate,
      release_blocked: null,
      autonomy_level: 1,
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
    routes[`GET ${A}/digital-workers/w1/monitor`] = () =>
      jsonResponse(monitor({ autonomy_level: null }));
    routes[`POST ${A}/digital-workers/w1/release`] = () =>
      jsonResponse({
        ...after,
        token: 'tok-fixture-123456',
        how_to_use: "Shown once. The worker sends it as 'Authorization: Worker <token>'.",
      });
    const view = renderWorker(before, ['worker:operate'], 'production');
    await userEvent.click(await screen.findByRole('button', { name: 'Release' }));
    const dialog = await screen.findByRole('dialog', { name: 'Release to production' });
    await userEvent.click(within(dialog).getByRole('combobox', { name: /Level/ }));
    const options = await screen.findAllByRole('option');
    expect(options.map((o) => o.textContent)).toEqual([
      'Level 0: Suggests only; a person acts',
      'Level 1: Acts after a person approves each case',
      'Level 2: Acts; a person approves exceptions',
    ]);
    await userEvent.click(options[1]!);
    await userEvent.type(
      within(dialog).getByRole('textbox', { name: /Reason/ }),
      'First release after certification.',
    );
    view.setWorker(after);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Release' }));
    const tokenDialog = await screen.findByRole('dialog', { name: "The worker's token" });
    expect(tokenDialog).toHaveTextContent('tok-fixture-123456');
    expect(tokenDialog).toHaveTextContent('Shown once');
    expect(within(tokenDialog).getByRole('button', { name: 'Copy the token' })).toBeInTheDocument();
    expect(bodyOf('POST', `${A}/digital-workers/w1/release`)).toEqual({
      level: 1,
      reason: 'First release after certification.',
    });
    // Nothing keeps the token: not the query cache, not storage.
    const cached = JSON.stringify(
      view.queryClient
        .getQueryCache()
        .getAll()
        .map((q) => q.state.data),
    );
    expect(cached).not.toContain('tok-fixture-123456');
    const mutations = JSON.stringify(
      view.queryClient
        .getMutationCache()
        .getAll()
        .map((m) => [m.state.data, m.state.variables]),
    );
    expect(mutations).not.toContain('tok-fixture-123456');
    for (const store of [sessionStorage, localStorage]) {
      for (let i = 0; i < store.length; i += 1) {
        expect(store.getItem(store.key(i) ?? '') ?? '').not.toContain('tok-fixture-123456');
      }
    }
    await userEvent.click(within(tokenDialog).getByRole('button', { name: 'I have copied it' }));
    await waitFor(() => expect(screen.queryByText('tok-fixture-123456')).toBeNull());
    const history = await screen.findByRole('table', { name: /Autonomy changes/ });
    expect(history).toHaveTextContent('First release after certification.');
  });

  it('monitors against the contract, warns when control is stale, rolls back and acknowledges alerts', async () => {
    const w = worker({
      status: 'in_production',
      certificate,
      release_blocked: null,
      autonomy_level: 2,
      confirmed_level: 2,
      confirmed_at: '2026-12-05T09:00:00Z',
      open_alerts: 1,
      autonomy_changes: [
        {
          kind: 'automatic_rollback',
          from_level: 3,
          to_level: 2,
          reason: 'Automatic: guardrail max-amount breached.',
          by: 'Automatic',
          certificate_id: null,
          at: '2026-12-05T10:00:00Z',
        },
      ],
    });
    routes[`GET ${A}/digital-workers/w1/monitor`] = () =>
      jsonResponse(monitor({ control_stale: true, alerts: [alert] }));
    routes[`POST ${A}/digital-workers/w1/rollback`] = () =>
      jsonResponse({ ...w, autonomy_level: 0 });
    routes[`POST ${A}/worker-alerts/a1/acknowledge`] = () =>
      jsonResponse({ ...alert, status: 'acknowledged' });
    renderWorker(w, ['worker:operate'], 'production');
    expect(await screen.findByText('The worker is not reading its level')).toBeInTheDocument();
    expect(await screen.findByText(/12 of the 20 reports needed/)).toBeInTheDocument();
    const measures = screen.getByRole('table', { name: /outcome contract measure/ });
    expect(rowCells(measures, 'Handling time')).toEqual([
      '45 min',
      '30 min',
      '± 10',
      'Lower is better',
      '12',
      'Too few reports',
    ]);
    const rates = screen.getByRole('table', { name: /Override, error and escalation/ });
    expect(rowCells(rates, /Reversed by people/)).toEqual(['25.0%', '10.0%', 'Too few reports']);
    expect(rowCells(rates, /Handed to a person/)).toEqual(['10.0%', '—', 'No limit']);
    const history = screen.getByRole('table', { name: /Autonomy changes/ });
    expect(history).toHaveTextContent('Rolled back automatically');
    expect(history).toHaveTextContent('Automatic');

    await userEvent.click(screen.getByRole('button', { name: 'Acknowledge: Guardrail breached' }));
    await waitFor(() => expect(calls('POST', `${A}/worker-alerts/a1/acknowledge`)).toBe(1));

    await userEvent.click(screen.getByRole('button', { name: 'Roll back' }));
    const dialog = await screen.findByRole('dialog', { name: 'Roll back' });
    await userEvent.click(within(dialog).getByRole('combobox', { name: /Level/ }));
    const options = await screen.findAllByRole('option');
    expect(options.map((o) => o.textContent)).toEqual([
      'Level 0: Suggests only; a person acts',
      'Level 1: Acts after a person approves each case',
    ]);
    await userEvent.click(options[0]!);
    await userEvent.type(
      within(dialog).getByRole('textbox', { name: /Reason/ }),
      'Drift seen in sample.',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Roll back' }));
    await waitFor(() =>
      expect(bodyOf('POST', `${A}/digital-workers/w1/rollback`)).toEqual({
        level: 0,
        reason: 'Drift seen in sample.',
      }),
    );
  });

  it('hides release and rollback without the operate permission', async () => {
    routes[`GET ${A}/digital-workers/w1/monitor`] = () => jsonResponse(monitor());
    renderWorker(
      worker({ status: 'in_production', certificate, release_blocked: null, autonomy_level: 2 }),
      [],
      'production',
    );
    expect(await screen.findByText(/People who operate Digital Workers/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Roll back' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Raise the level/ })).toBeNull();
  });
});

// ---------------------------------------------------------------- my alerts

describe('My worker alerts', () => {
  it('lists the owner’s open alerts with a link to the worker', async () => {
    routes[`GET ${A}/worker-alerts`] = () => jsonResponse([alert]);
    renderWithRouter(<MyWorkerAlertsCard />);
    const card = await screen.findByRole('region', {
      name: /Your Digital Worker alerts \(1 open\)/,
    });
    const link = within(card).getByRole('link', { name: 'Intake worker: Guardrail breached' });
    expect(link).toHaveAttribute('href', '/digital-workers/w1?tab=production');
    expect(card).toHaveTextContent('breach of guardrail max-amount on case R-7');
  });

  it('shows nothing when there are no open alerts', async () => {
    routes[`GET ${A}/worker-alerts`] = () => jsonResponse([]);
    const { container } = renderWithRouter(<MyWorkerAlertsCard />);
    await waitFor(() => expect(calls('GET', `${A}/worker-alerts`)).toBe(1));
    expect(container.querySelector('section')).toBeNull();
  });
});
