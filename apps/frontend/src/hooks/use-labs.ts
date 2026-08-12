// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Lab domain hooks. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  AttackCoverage,
  Lab,
  LabAction,
  LabActionResult,
  LabCreateInput,
  LabStatusCounts,
  LabSummary,
  LabTemplate,
  LabUpdateInput,
  MessageResponse,
  Page,
  Snapshot,
  Tag,
  VerifyResult,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast } from '@/lib/stores';

/**
 * Lab list filters.
 *
 * The index signature is required so the object can be passed straight to the
 * API client's query-string builder without a cast at every call site.
 */
export interface LabFilters {
  page?: number;
  page_size?: number;
  q?: string;
  sort?: string;
  status?: string[];
  category?: string[];
  difficulty?: string[];
  tags?: string[];
  favorites_only?: boolean;
  include_archived?: boolean;
  [key: string]: unknown;
}

export function useLabs(filters: LabFilters = {}) {
  return useQuery({
    queryKey: queryKeys.labs.list(filters),
    queryFn: () => api.get<Page<LabSummary>>('/labs', filters),
    placeholderData: (previous) => previous, // keeps the table stable while paging
  });
}

export function useLab(labId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.labs.detail(labId ?? ''),
    queryFn: () => api.get<Lab>(`/labs/${labId}`),
    enabled: Boolean(labId),
  });
}

export function useLabStats() {
  return useQuery({
    queryKey: queryKeys.labs.stats(),
    queryFn: () => api.get<LabStatusCounts>('/labs/stats'),
  });
}

export function useLabTags() {
  return useQuery({
    queryKey: queryKeys.labs.tags(),
    queryFn: () => api.get<Tag[]>('/labs/tags'),
    staleTime: 120_000,
  });
}

export function useLabStateMachine() {
  return useQuery({
    queryKey: queryKeys.labs.stateMachine(),
    queryFn: () =>
      api.get<{
        transitions: Record<string, Record<string, string>>;
        descriptions: Record<string, string>;
        editable_statuses: string[];
        deletable_statuses: string[];
      }>('/labs/state-machine'),
    staleTime: Infinity, // the machine is a compile-time constant on the server
  });
}

export function useCreateLab() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: LabCreateInput) => api.post<Lab>('/labs', input),
    onSuccess: (lab) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.all });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.all });
      toast.success('Lab created', `'${lab.name}' is ready to configure and start.`);
    },
  });
}

export function useUpdateLab(labId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: LabUpdateInput) => api.patch<Lab>(`/labs/${labId}`, input),
    onSuccess: (lab) => {
      queryClient.setQueryData(queryKeys.labs.detail(labId), lab);
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.lists() });
      toast.success('Lab updated');
    },
  });
}

export function useDeleteLab() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ labId, hard = false }: { labId: string; hard?: boolean }) =>
      api.delete<MessageResponse>(`/labs/${labId}`, { hard }),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.all });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.all });
      toast.success(result.message, result.detail ?? undefined);
    },
  });
}

export function useCloneLab() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ labId, name }: { labId: string; name?: string }) =>
      api.post<Lab>(`/labs/${labId}/clone`, name ? { name } : {}),
    onSuccess: (lab) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.all });
      toast.success('Lab cloned', `Created '${lab.name}'.`);
    },
  });
}

/**
 * Run a lifecycle action.
 *
 * Partial success is reported honestly: when some services started and others
 * failed, the user sees a warning naming the failures rather than a green tick.
 */
export function useLabAction(labId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ action, force = false }: { action: LabAction; force?: boolean }) =>
      api.post<LabActionResult>(`/labs/${labId}/actions/${action}`, { force }),
    onSuccess: ({ result, lab }) => {
      queryClient.setQueryData(queryKeys.labs.detail(labId), lab);
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.lists() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.stats() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.containers.all });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.all });

      const failedNames = Object.keys(result.failed);
      if (failedNames.length && result.succeeded.length) {
        toast.warning(
          `Lab partially ${result.action}ed`,
          `${result.succeeded.length} service(s) succeeded; failed: ${failedNames.join(', ')}`,
        );
      } else if (failedNames.length) {
        toast.error(`Could not ${result.action} lab`, result.message);
      } else {
        toast.success(result.message || `Lab ${result.action}ed`);
      }
    },
  });
}

export function useReconcileLab(labId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<Lab>(`/labs/${labId}/reconcile`),
    onSuccess: (lab) => {
      queryClient.setQueryData(queryKeys.labs.detail(labId), lab);
      // Reconcile exists precisely because the recorded state has drifted from
      // Docker, so every view showing that state is stale too. Writing only the
      // detail cache left the lab list, the status counters, the dashboard and
      // the container list still showing the pre-reconcile values — the same
      // wrong answer the user pressed the button to correct. `useLabAction`
      // already invalidates this set; reconcile has more reason to, not less.
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.lists() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.stats() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.containers.all });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.all });
      toast.success('Reconciled with Docker', `Lab is ${lab.status}.`);
    },
  });
}

export function useToggleFavorite() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ labId, favorite }: { labId: string; favorite: boolean }) =>
      api.post<MessageResponse>(`/labs/${labId}/favorite`, { favorite }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.lists() });
    },
  });
}

export function useExportLab() {
  return useMutation({
    mutationFn: async ({ labId, slug }: { labId: string; slug: string }) => {
      await api.download(`/labs/${labId}/export`, `${slug}.cyberforge.json`);
    },
    onSuccess: () => toast.success('Lab exported'),
  });
}

export function useImportLab() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (document: Record<string, unknown>) => api.post<Lab>('/labs/import', document),
    onSuccess: (lab) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.all });
      toast.success('Lab imported', `Created '${lab.name}' as a private draft.`);
    },
  });
}

// =========================================================== snapshots

export function useSnapshots(labId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.labs.snapshots(labId ?? ''),
    queryFn: () => api.get<Snapshot[]>(`/labs/${labId}/snapshots`),
    enabled: Boolean(labId),
  });
}

export function useCreateSnapshot(labId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { name: string; description?: string; include_volume_data?: boolean }) =>
      api.post<Snapshot>(`/labs/${labId}/snapshots`, input),
    onSuccess: (snapshot) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.snapshots(labId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.detail(labId) });
      // Reports what the server *did*, not what was asked for. Volume capture
      // can be refused server-side, and a message promising data that was not
      // captured is the exact failure this feature has to avoid.
      toast.success(
        'Snapshot created',
        snapshot.captures_volume_data
          ? `'${snapshot.name}' captured the lab definition and ${snapshot.volume_archive_count} volume(s).`
          : `'${snapshot.name}' captured the lab definition. Volume contents are not included.`,
      );
    },
  });
}

export function useRestoreSnapshot(labId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      snapshotId,
      restoreVolumeData = false,
    }: {
      snapshotId: string;
      restoreVolumeData?: boolean;
    }) =>
      api.post<Lab>(`/labs/${labId}/snapshots/${snapshotId}/restore`, {
        create_safety_snapshot: true,
        start_after_restore: false,
        restore_volume_data: restoreVolumeData,
      }),
    onSuccess: (lab) => {
      queryClient.setQueryData(queryKeys.labs.detail(labId), lab);
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.snapshots(labId) });
      // The volume half is deferred to the next start by design, so saying
      // "restored" without qualification would overstate what just happened.
      const staged = (lab.config?.pending_volume_restore as unknown[] | undefined)?.length ?? 0;
      toast.success(
        'Snapshot restored',
        staged
          ? `A safety snapshot was taken first. ${staged} volume archive(s) will be written when the lab next starts.`
          : 'A safety snapshot of the previous state was taken first.',
      );
    },
  });
}

export function useDeleteSnapshot(labId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (snapshotId: string) =>
      api.delete<MessageResponse>(`/labs/${labId}/snapshots/${snapshotId}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.snapshots(labId) });
      toast.success('Snapshot deleted');
    },
  });
}

// =========================================================== templates

/**
 * Template discovery filters.
 *
 * `attack` matches a technique **id** exactly — `T119` must not match `T1190`,
 * which the server enforces by comparing quoted tokens rather than substrings.
 */
export interface TemplateFilters {
  category?: string;
  difficulty?: string;
  tag?: string;
  attack?: string;
  q?: string;
  page_size?: number;
  [key: string]: unknown;
}

export function useLabTemplates(filters: TemplateFilters = {}) {
  // Empty strings are what the controls produce when cleared; sending them
  // would filter on the empty value rather than not filtering at all.
  const active = Object.fromEntries(
    Object.entries(filters).filter(([, value]) => value !== '' && value != null),
  );
  return useQuery({
    queryKey: queryKeys.labs.templates(active),
    queryFn: () => api.get<Page<LabTemplate>>('/labs/templates', { page_size: 50, ...active }),
    staleTime: 120_000,
    placeholderData: (previous) => previous, // no flash of empty while filtering
  });
}

export function useAttackCoverage() {
  return useQuery({
    queryKey: queryKeys.labs.attackCoverage(),
    queryFn: () => api.get<AttackCoverage>('/labs/templates/attack-coverage'),
    staleTime: 120_000,
  });
}

/**
 * Ask the server whether the lab's objective has been met.
 *
 * Deliberately not a query: verification runs a probe inside the lab, so it
 * happens when the user asks for it and never on a background refetch.
 */
export function useVerifyLab(labId: string) {
  return useMutation({
    mutationFn: (answer?: string) =>
      api.post<VerifyResult>(`/labs/${labId}/verify`, answer ? { answer } : {}),
    onSuccess: (result) => {
      if (result.unverifiable) {
        toast.info('Nothing to verify', result.detail);
      } else if (result.passed) {
        toast.success('Objective met', result.detail);
      } else {
        toast.warning('Not yet', result.hint ?? result.detail);
      }
    },
  });
}

export function useInstantiateTemplate() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      templateId,
      name,
      startImmediately = false,
    }: {
      templateId: string;
      name?: string;
      startImmediately?: boolean;
    }) =>
      api.post<Lab>(`/labs/templates/${templateId}/instantiate`, {
        ...(name ? { name } : {}),
        start_immediately: startImmediately,
      }),
    onSuccess: (lab) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.all });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.all });
      toast.success('Lab created from template', `'${lab.name}' is ready.`);
    },
  });
}
