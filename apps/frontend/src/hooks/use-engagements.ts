// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Engagement, finding and evidence hooks — the pen-testing domain. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  CvssResult,
  Engagement,
  EngagementInput,
  EngagementStatistics,
  EngagementStatus,
  Evidence,
  Finding,
  FindingInput,
  FindingStatus,
  FindingTemplate,
  MessageResponse,
  Page,
  Target,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast } from '@/lib/stores';

export interface EngagementFilters {
  page?: number;
  page_size?: number;
  q?: string;
  sort?: string;
  status?: string;
  mine?: boolean;
  [key: string]: unknown;
}

export function useEngagements(filters: EngagementFilters = {}) {
  return useQuery({
    queryKey: queryKeys.engagements.list(filters),
    queryFn: () => api.get<Page<Engagement>>('/engagements', filters),
    placeholderData: (previous) => previous,
  });
}

export function useEngagement(engagementId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.engagements.detail(engagementId ?? ''),
    queryFn: () => api.get<Engagement>(`/engagements/${engagementId}`),
    enabled: Boolean(engagementId),
  });
}

export function useEngagementStatistics(engagementId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.engagements.statistics(engagementId ?? ''),
    queryFn: () => api.get<EngagementStatistics>(`/engagements/${engagementId}/statistics`),
    enabled: Boolean(engagementId),
  });
}

export function useCreateEngagement() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: EngagementInput) => api.post<Engagement>('/engagements', input),
    onSuccess: (engagement) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.engagements.all });
      toast.success(`Engagement "${engagement.name}" opened`);
    },
  });
}

export function useUpdateEngagement(engagementId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Partial<EngagementInput>) =>
      api.patch<Engagement>(`/engagements/${engagementId}`, input),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.engagements.all });
      toast.success('Engagement updated');
    },
  });
}

export function useSetEngagementStatus(engagementId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (status: EngagementStatus) =>
      api.post<Engagement>(`/engagements/${engagementId}/status`, { status }),
    onSuccess: (engagement) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.engagements.all });
      toast.success(`Engagement moved to ${engagement.status}`);
    },
    // The 409 for "still has open findings" carries the actionable message, so
    // it is surfaced verbatim rather than replaced with a generic failure.
    onError: (error: Error) => toast.error('Could not change status', error.message),
  });
}

export function useDeleteEngagement() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (engagementId: string) =>
      api.delete<MessageResponse>(`/engagements/${engagementId}`),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.engagements.all });
      toast.success(response.message);
    },
  });
}

// ------------------------------------------------------------------ targets

export function useAddTarget(engagementId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      identifier: string;
      kind?: string;
      description?: string | null;
      criticality?: string;
      lab_id?: string | null;
      in_scope?: boolean;
    }) => api.post<Target>(`/engagements/${engagementId}/targets`, input),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.engagements.detail(engagementId),
      });
      toast.success('Target added to scope');
    },
  });
}

export function useRemoveTarget(engagementId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (targetId: string) =>
      api.delete<MessageResponse>(`/engagements/${engagementId}/targets/${targetId}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.engagements.detail(engagementId),
      });
    },
  });
}

// ----------------------------------------------------------------- findings

export interface FindingFilters {
  page?: number;
  page_size?: number;
  q?: string;
  sort?: string;
  severity?: string;
  status?: string;
  [key: string]: unknown;
}

export function useFindings(engagementId: string | undefined, filters: FindingFilters = {}) {
  return useQuery({
    queryKey: queryKeys.engagements.findings(engagementId ?? '', filters),
    queryFn: () => api.get<Page<Finding>>(`/engagements/${engagementId}/findings`, filters),
    enabled: Boolean(engagementId),
    placeholderData: (previous) => previous,
  });
}

export function useFinding(findingId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.findings.detail(findingId ?? ''),
    queryFn: () => api.get<Finding>(`/findings/${findingId}`),
    enabled: Boolean(findingId),
  });
}

export function useFindingTemplates(category?: string) {
  return useQuery({
    queryKey: queryKeys.findings.templates(category),
    queryFn: () =>
      api.get<FindingTemplate[]>('/finding-templates', category ? { category } : {}),
    staleTime: 300_000, // templates change rarely
  });
}

/** Invalidate everything a finding change can affect. */
function invalidateFinding(
  queryClient: ReturnType<typeof useQueryClient>,
  engagementId: string,
  findingId?: string,
) {
  void queryClient.invalidateQueries({ queryKey: queryKeys.engagements.detail(engagementId) });
  void queryClient.invalidateQueries({
    queryKey: queryKeys.engagements.statistics(engagementId),
  });
  void queryClient.invalidateQueries({ queryKey: ['engagements', engagementId, 'findings'] });
  if (findingId) {
    void queryClient.invalidateQueries({ queryKey: queryKeys.findings.detail(findingId) });
  }
}

export function useCreateFinding(engagementId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: FindingInput) =>
      api.post<Finding>(`/engagements/${engagementId}/findings`, input),
    onSuccess: (finding) => {
      invalidateFinding(queryClient, engagementId);
      toast.success(`${finding.reference} recorded`, finding.title);
    },
  });
}

export function useUpdateFinding(engagementId: string, findingId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Partial<FindingInput>) =>
      api.patch<Finding>(`/findings/${findingId}`, input),
    onSuccess: () => {
      invalidateFinding(queryClient, engagementId, findingId);
      toast.success('Finding updated');
    },
  });
}

export function useSetFindingStatus(engagementId: string, findingId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (status: FindingStatus) =>
      api.post<Finding>(`/findings/${findingId}/status`, { status }),
    onSuccess: (finding) => {
      invalidateFinding(queryClient, engagementId, findingId);
      toast.success(`${finding.reference} is now ${finding.status.replace('_', ' ')}`);
    },
  });
}

export function useRetestFinding(engagementId: string, findingId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { passed: boolean; notes?: string }) =>
      api.post<Finding>(`/findings/${findingId}/retest`, input),
    onSuccess: (finding) => {
      invalidateFinding(queryClient, engagementId, findingId);
      toast[finding.retest_result === 'passed' ? 'success' : 'warning'](
        finding.retest_result === 'passed'
          ? `${finding.reference} verified as fixed`
          : `${finding.reference} still reproduces — reopened`,
      );
    },
  });
}

export function useDeleteFinding(engagementId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (findingId: string) => api.delete<MessageResponse>(`/findings/${findingId}`),
    onSuccess: (response) => {
      invalidateFinding(queryClient, engagementId);
      toast.success(response.message);
    },
  });
}

// ----------------------------------------------------------------- evidence

export function useAddEvidence(engagementId: string, findingId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      kind?: string;
      caption?: string | null;
      content?: string | null;
      content_language?: string | null;
      storage_object_id?: string | null;
    }) => api.post<Evidence>(`/findings/${findingId}/evidence`, input),
    onSuccess: () => {
      invalidateFinding(queryClient, engagementId, findingId);
      toast.success('Evidence attached');
    },
  });
}

export function useRemoveEvidence(engagementId: string, findingId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (evidenceId: string) =>
      api.delete<MessageResponse>(`/findings/${findingId}/evidence/${evidenceId}`),
    onSuccess: () => invalidateFinding(queryClient, engagementId, findingId),
  });
}

// --------------------------------------------------------------------- CVSS

/**
 * Score a CVSS v3.1 vector.
 *
 * Scored server-side rather than in the browser so one implementation of the
 * formula exists, and so the score a report shows is the score the API stored.
 */
export function useScoreCvss() {
  return useMutation({
    mutationFn: (vector: string) => api.post<CvssResult>('/cvss/score', { vector }),
  });
}
