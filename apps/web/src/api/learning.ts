import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, withQuery } from './client';
import type {
  AssistantIn,
  AssistantOut,
  BatchDecisionIn,
  DecisionsIn,
  DecisionsOut,
  DecisionStats,
  MemoryBatchDetail,
  MemoryBatchesOut,
  Proposal,
  ProposalDecisionIn,
  ProposalIn,
  ProposalReleaseIn,
  ProposalsOut,
  SampleCheckIn,
  SharedMemoryOut,
  SharingAgreementIn,
  SharingAgreementOut,
  Skill,
  SkillDecisionIn,
  SkillsDrafted,
  SkillsOut,
} from './learning-types';

const enc = encodeURIComponent;

export const learningKeys = {
  all: ['learning'] as const,
  agreement: (tenantId: string) => ['learning', 'agreement', tenantId] as const,
  batchesAll: ['learning', 'batches'] as const,
  batches: (tenantId: string) => ['learning', 'batches', tenantId] as const,
  batch: (id: string) => ['learning', 'batch', id] as const,
  sharedMemory: (subjectType: string | null) =>
    ['learning', 'shared-memory', subjectType ?? ''] as const,
  skills: (projectId: string) => ['learning', 'skills', projectId] as const,
  decisionStats: (projectId: string) => ['learning', 'decision-stats', projectId] as const,
  projectProposals: (projectId: string) => ['learning', 'proposals', 'project', projectId] as const,
  queueAll: ['learning', 'proposals', 'queue'] as const,
  queue: (status: string | null) => ['learning', 'proposals', 'queue', status ?? ''] as const,
};

// ---------- Sharing contract ----------

export function useSharingAgreement(tenantId: string) {
  return useQuery({
    queryKey: learningKeys.agreement(tenantId),
    queryFn: ({ signal }) =>
      api.get<SharingAgreementOut>(`/tenants/${enc(tenantId)}/sharing-agreement`, { signal }),
  });
}

/** Records what the customer's contract says. Every record is kept; the latest applies. */
export function useRecordSharingAgreement(tenantId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: SharingAgreementIn) =>
      api.post<SharingAgreementOut>(`/tenants/${enc(tenantId)}/sharing-agreement`, body),
    onSuccess: (out) => {
      qc.setQueryData(learningKeys.agreement(tenantId), out);
      void qc.invalidateQueries({ queryKey: learningKeys.batches(tenantId) });
    },
  });
}

// ---------- Shared-memory batches ----------

export function useMemoryBatches(tenantId: string | null) {
  return useQuery({
    queryKey: learningKeys.batches(tenantId ?? ''),
    queryFn: ({ signal }) =>
      api.get<MemoryBatchesOut>(`/tenants/${enc(tenantId ?? '')}/memory-batches`, { signal }),
    enabled: tenantId !== null && tenantId !== '',
  });
}

/**
 * Batches of several tenants at once (the curator's Home card). The API lists batches per tenant
 * only, so this makes one request per tenant.
 */
export function useMemoryBatchesOf(tenantIds: readonly string[], enabled = true) {
  return useQueries({
    queries: tenantIds.map((id) => ({
      queryKey: learningKeys.batches(id),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api.get<MemoryBatchesOut>(`/tenants/${enc(id)}/memory-batches`, { signal }),
      enabled,
    })),
  });
}

function useBatchChanged() {
  const qc = useQueryClient();
  return (b: MemoryBatchDetail) => {
    qc.setQueryData(learningKeys.batch(b.id), b);
    void qc.invalidateQueries({ queryKey: learningKeys.batches(b.tenant_id) });
  };
}

export function useBuildBatch(tenantId: string) {
  const changed = useBatchChanged();
  return useMutation({
    mutationFn: () => api.post<MemoryBatchDetail>(`/tenants/${enc(tenantId)}/memory-batches`),
    onSuccess: (b) => changed(b),
  });
}

export function useMemoryBatch(id: string | null) {
  return useQuery({
    queryKey: learningKeys.batch(id ?? ''),
    queryFn: ({ signal }) =>
      api.get<MemoryBatchDetail>(`/memory-batches/${enc(id ?? '')}`, { signal }),
    enabled: id !== null && id !== '',
  });
}

export function useCheckSample(batchId: string) {
  const changed = useBatchChanged();
  return useMutation({
    mutationFn: (body: SampleCheckIn) =>
      api.post<MemoryBatchDetail>(`/memory-batches/${enc(batchId)}/checks`, body),
    onSuccess: (b) => changed(b),
  });
}

export function useDecideBatch(batchId: string) {
  const changed = useBatchChanged();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: BatchDecisionIn) =>
      api.post<MemoryBatchDetail>(`/memory-batches/${enc(batchId)}/decision`, body),
    onSuccess: (b) => {
      changed(b);
      void qc.invalidateQueries({ queryKey: ['learning', 'shared-memory'] });
    },
  });
}

/** Promoted patterns across customers. No tenant appears. */
export function useSharedMemory(subjectType: string | null) {
  return useQuery({
    queryKey: learningKeys.sharedMemory(subjectType),
    queryFn: ({ signal }) =>
      api.get<SharedMemoryOut>(
        withQuery('/shared-memory', { subject_type: subjectType ?? undefined }),
        { signal },
      ),
  });
}

// ---------- Project skills ----------

export function useSkills(projectId: string) {
  return useQuery({
    queryKey: learningKeys.skills(projectId),
    queryFn: ({ signal }) => api.get<SkillsOut>(`/projects/${enc(projectId)}/skills`, { signal }),
  });
}

export function useDraftSkills(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<SkillsDrafted>(`/projects/${enc(projectId)}/skills/draft`),
    onSuccess: () => qc.invalidateQueries({ queryKey: learningKeys.skills(projectId) }),
  });
}

export function useDecideSkill(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: SkillDecisionIn }) =>
      api.post<Skill>(`/skills/${enc(id)}/decision`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: learningKeys.skills(projectId) }),
  });
}

// ---------- Decision model ----------

export function useDecisionStats(projectId: string) {
  return useQuery({
    queryKey: learningKeys.decisionStats(projectId),
    queryFn: ({ signal }) =>
      api.get<DecisionStats>(`/projects/${enc(projectId)}/decisions/stats`, { signal }),
  });
}

export function useSendDecisions(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: DecisionsIn) =>
      api.post<DecisionsOut>(`/projects/${enc(projectId)}/decisions`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: learningKeys.decisionStats(projectId) }),
  });
}

// ---------- Ontology proposals ----------

export function useProjectProposals(projectId: string) {
  return useQuery({
    queryKey: learningKeys.projectProposals(projectId),
    queryFn: ({ signal }) =>
      api.get<ProposalsOut>(`/projects/${enc(projectId)}/ontology-proposals`, { signal }),
  });
}

export function usePropose(projectId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ProposalIn) =>
      api.post<Proposal>(`/projects/${enc(projectId)}/ontology-proposals`, body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: learningKeys.projectProposals(projectId) });
      void qc.invalidateQueries({ queryKey: learningKeys.queueAll });
    },
  });
}

/** The curators' queue. The customer and project are not shown. */
export function useProposalQueue(status: string | null, enabled = true) {
  return useQuery({
    queryKey: learningKeys.queue(status),
    queryFn: ({ signal }) =>
      api.get<ProposalsOut>(withQuery('/ontology-proposals', { status: status ?? undefined }), {
        signal,
      }),
    enabled,
  });
}

export function useDecideProposal() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: ProposalDecisionIn }) =>
      api.post<Proposal>(`/ontology-proposals/${enc(id)}/decision`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: learningKeys.queueAll }),
  });
}

export function useReleaseProposal() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: ProposalReleaseIn }) =>
      api.post<Proposal>(`/ontology-proposals/${enc(id)}/release`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: learningKeys.queueAll }),
  });
}

// ---------- Blueprint assistant ----------

/** Questions, suggestions and a checked draft. Nothing is saved, so this is a plain request. */
export function useBlueprintAssistant(projectId: string) {
  return useMutation({
    mutationFn: (body: AssistantIn) =>
      api.post<AssistantOut>(`/projects/${enc(projectId)}/blueprint-assistant`, body),
  });
}
