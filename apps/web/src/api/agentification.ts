import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from './client';
import type {
  CandidatesOut,
  CertificateCheck,
  DesignIn,
  EligibleOwner,
  EndpointIn,
  LevelIn,
  Monitor,
  ProcessLogImport,
  ProcessLogIn,
  ReleaseOut,
  SavedDesign,
  Scenario,
  ScenarioIn,
  TestRun,
  TestRunDetail,
  TestRunStarted,
  Worker,
  WorkerAlert,
  WorkerDetail,
  WorkerIn,
  WorkflowsOut,
} from './agentification-types';

const enc = encodeURIComponent;

export const agentificationKeys = {
  all: ['agentification'] as const,
  processLogs: (connectionId: string) => ['agentification', 'process-logs', connectionId] as const,
  workflows: (projectId: string) => ['agentification', 'workflows', projectId] as const,
  candidates: (projectId: string) => ['agentification', 'candidates', projectId] as const,
  owners: (projectId: string) => ['agentification', 'owners', projectId] as const,
  workers: (projectId: string) => ['agentification', 'workers', projectId] as const,
  worker: (id: string) => ['agentification', 'worker', id] as const,
  /** Everything that belongs to one worker (detail, scenarios, runs, monitor). */
  workerAll: (id: string) => ['agentification', 'worker', id] as const,
  scenarios: (id: string) => ['agentification', 'worker', id, 'scenarios'] as const,
  runs: (id: string) => ['agentification', 'worker', id, 'runs'] as const,
  run: (id: string, runId: string) => ['agentification', 'worker', id, 'run', runId] as const,
  monitor: (id: string) => ['agentification', 'worker', id, 'monitor'] as const,
  myAlerts: () => ['agentification', 'my-alerts'] as const,
};

const ACTIVE_RUN = ['queued', 'running'];
export const RUN_POLL_MS = 2000;

// ---------- Process logs and workflows ----------

export function useProcessLogs(connectionId: string) {
  return useQuery({
    queryKey: agentificationKeys.processLogs(connectionId),
    queryFn: ({ signal }) =>
      api.get<ProcessLogImport[]>(`/source-connections/${enc(connectionId)}/process-logs`, {
        signal,
      }),
  });
}

/** Imports one process-log file. Workflows and candidates of every project are rebuilt from it. */
export function useUploadProcessLog(connectionId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ProcessLogIn) =>
      api.post<ProcessLogImport>(`/source-connections/${enc(connectionId)}/process-logs`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: agentificationKeys.all }),
  });
}

export function useWorkflows(projectId: string) {
  return useQuery({
    queryKey: agentificationKeys.workflows(projectId),
    queryFn: ({ signal }) =>
      api.get<WorkflowsOut>(`/projects/${enc(projectId)}/workflows`, { signal }),
  });
}

export function useCandidates(projectId: string) {
  return useQuery({
    queryKey: agentificationKeys.candidates(projectId),
    queryFn: ({ signal }) =>
      api.get<CandidatesOut>(`/projects/${enc(projectId)}/agentification/candidates`, { signal }),
  });
}

// ---------- Workers ----------

export function useEligibleOwners(projectId: string, enabled = true) {
  return useQuery({
    queryKey: agentificationKeys.owners(projectId),
    queryFn: ({ signal }) =>
      api.get<EligibleOwner[]>(`/projects/${enc(projectId)}/digital-workers/eligible-owners`, {
        signal,
      }),
    enabled,
  });
}

export function useWorkers(projectId: string) {
  return useQuery({
    queryKey: agentificationKeys.workers(projectId),
    queryFn: ({ signal }) =>
      api.get<Worker[]>(`/projects/${enc(projectId)}/digital-workers`, { signal }),
  });
}

export function useCreateWorker(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: WorkerIn) =>
      api.post<Worker>(`/projects/${enc(projectId)}/digital-workers`, body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: agentificationKeys.candidates(projectId) });
      void qc.invalidateQueries({ queryKey: agentificationKeys.workers(projectId) });
    },
  });
}

export function useWorker(id: string) {
  return useQuery({
    queryKey: agentificationKeys.worker(id),
    queryFn: ({ signal }) => api.get<WorkerDetail>(`/digital-workers/${enc(id)}`, { signal }),
  });
}

/** Most worker actions answer with the whole worker; it replaces the cached one. */
function useWorkerChanged(id: string) {
  const qc = useQueryClient();
  return (w?: WorkerDetail) => {
    if (w) qc.setQueryData(agentificationKeys.worker(id), w);
    void qc.invalidateQueries({ queryKey: agentificationKeys.workerAll(id) });
    void qc.invalidateQueries({ queryKey: ['agentification', 'workers'] });
    void qc.invalidateQueries({ queryKey: agentificationKeys.myAlerts() });
  };
}

/** Saves a new design version (append-only); parts left out keep their previous value. */
export function useSaveDesign(id: string) {
  const changed = useWorkerChanged(id);
  return useMutation({
    mutationFn: (body: DesignIn) =>
      api.put<SavedDesign>(`/digital-workers/${enc(id)}/design`, body),
    onSuccess: () => changed(),
  });
}

export function useApproveDesign(id: string) {
  const changed = useWorkerChanged(id);
  return useMutation({
    mutationFn: (note: string) =>
      api.post<WorkerDetail>(`/digital-workers/${enc(id)}/design/approve`, { note }),
    onSuccess: (w) => changed(w),
  });
}

// ---------- Test range ----------

export function useSetEndpoint(id: string) {
  const changed = useWorkerChanged(id);
  return useMutation({
    mutationFn: (body: EndpointIn) => api.put<Worker>(`/digital-workers/${enc(id)}/endpoint`, body),
    onSuccess: () => changed(),
  });
}

export function useScenarios(id: string) {
  return useQuery({
    queryKey: agentificationKeys.scenarios(id),
    queryFn: ({ signal }) =>
      api.get<Scenario[]>(`/digital-workers/${enc(id)}/scenarios`, { signal }),
  });
}

export function useAddScenario(id: string) {
  const changed = useWorkerChanged(id);
  return useMutation({
    mutationFn: (body: ScenarioIn) =>
      api.post<Scenario>(`/digital-workers/${enc(id)}/scenarios`, body),
    onSuccess: () => changed(),
  });
}

export function useRetireScenario(id: string) {
  const changed = useWorkerChanged(id);
  return useMutation({
    mutationFn: (scenarioId: string) =>
      api.post<undefined>(`/digital-workers/${enc(id)}/scenarios/${enc(scenarioId)}/retire`),
    onSuccess: () => changed(),
  });
}

export function useTestRuns(id: string) {
  return useQuery({
    queryKey: agentificationKeys.runs(id),
    queryFn: ({ signal }) =>
      api.get<TestRun[]>(`/digital-workers/${enc(id)}/test-runs`, { signal }),
    refetchInterval: (q) =>
      (q.state.data ?? []).some((r) => ACTIVE_RUN.includes(r.status)) ? RUN_POLL_MS : false,
  });
}

/** One run with per-scenario results, polled while it is queued or running. */
export function useTestRun(id: string, runId: string | null) {
  return useQuery({
    queryKey: agentificationKeys.run(id, runId ?? ''),
    queryFn: ({ signal }) =>
      api.get<TestRunDetail>(`/digital-workers/${enc(id)}/test-runs/${enc(runId ?? '')}`, {
        signal,
      }),
    enabled: runId !== null,
    refetchInterval: (q) =>
      q.state.data && !ACTIVE_RUN.includes(q.state.data.status) ? false : RUN_POLL_MS,
  });
}

export function useStartTestRun(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<TestRunStarted>(`/digital-workers/${enc(id)}/test-runs`),
    onSuccess: () => qc.invalidateQueries({ queryKey: agentificationKeys.runs(id) }),
  });
}

/** Checks the certificate's signature with the platform key. Started on purpose, so a mutation. */
export function useVerifyCertificate() {
  return useMutation({
    mutationFn: (certificateId: string) =>
      api.get<CertificateCheck>(`/worker-certificates/${enc(certificateId)}/verify`),
  });
}

// ---------- Production ----------

/**
 * Releases the worker, or raises its level. The first release returns the worker's token once:
 * the caller shows it and drops it; it is never put in the query cache.
 */
export interface ReleaseVars {
  body: LevelIn;
  /** Receives the token of the first release, once. */
  onToken: (token: string, howToUse: string) => void;
}

export function useReleaseWorker(id: string) {
  const changed = useWorkerChanged(id);
  return useMutation({
    // The token goes straight to `onToken` and is dropped from the result, so neither the query
    // cache nor the mutation cache ever holds it.
    mutationFn: async ({ body, onToken }: ReleaseVars): Promise<WorkerDetail> => {
      const out = await api.post<ReleaseOut>(`/digital-workers/${enc(id)}/release`, body);
      const { token, how_to_use: how, ...worker } = out;
      if (token) onToken(token, how ?? '');
      return worker;
    },
    onSuccess: (w) => changed(w),
  });
}

export function useRollbackWorker(id: string) {
  const changed = useWorkerChanged(id);
  return useMutation({
    mutationFn: (body: LevelIn) =>
      api.post<WorkerDetail>(`/digital-workers/${enc(id)}/rollback`, body),
    onSuccess: (w) => changed(w),
  });
}

export function useMonitor(id: string, pollSeconds: number | null) {
  return useQuery({
    queryKey: agentificationKeys.monitor(id),
    queryFn: ({ signal }) => api.get<Monitor>(`/digital-workers/${enc(id)}/monitor`, { signal }),
    refetchInterval: pollSeconds ? pollSeconds * 1000 : false,
    refetchIntervalInBackground: false,
  });
}

/** Open alerts for which the signed-in person is the named owner. */
export function useMyWorkerAlerts() {
  return useQuery({
    queryKey: agentificationKeys.myAlerts(),
    queryFn: ({ signal }) => api.get<WorkerAlert[]>('/worker-alerts', { signal }),
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  });
}

export function useAcknowledgeAlert(workerId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (alertId: string) =>
      api.post<WorkerAlert>(`/worker-alerts/${enc(alertId)}/acknowledge`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: agentificationKeys.workerAll(workerId) });
      void qc.invalidateQueries({ queryKey: agentificationKeys.myAlerts() });
    },
  });
}
