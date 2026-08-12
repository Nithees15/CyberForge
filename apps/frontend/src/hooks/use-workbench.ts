// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Payload-workbench and exposure hooks. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  Exposure,
  PayloadEntry,
  SavedRequest,
  WorkbenchResult,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast } from '@/lib/stores';

export interface WorkbenchInput {
  service_name: string;
  method: string;
  port: number;
  path: string;
  headers?: Record<string, string>;
  body?: string | null;
}

/**
 * Send a crafted request.
 *
 * Not a query: a request is fired when the user asks, and firing it on a
 * background refetch would replay a payload against the target unbidden.
 */
export function useWorkbenchSend(labId: string) {
  return useMutation({
    mutationFn: (input: WorkbenchInput) =>
      api.post<WorkbenchResult>(`/labs/${labId}/workbench/send`, input),
    onError: (error: Error) => toast.error('Request failed', error.message),
  });
}

export function useSavedRequests(labId?: string) {
  return useQuery({
    queryKey: queryKeys.workbench.saved(labId),
    queryFn: () =>
      api.get<SavedRequest[]>('/workbench/requests', labId ? { lab_id: labId } : undefined),
  });
}

export function useSaveRequest() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: WorkbenchInput & { name: string; lab_id?: string }) =>
      api.post<SavedRequest>('/workbench/requests', input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.workbench.all });
      toast.success('Request saved');
    },
  });
}

export function useDeleteSavedRequest() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.delete(`/workbench/requests/${id}`),
    onSuccess: () => void client.invalidateQueries({ queryKey: queryKeys.workbench.all }),
  });
}

export function usePayloads(category?: string) {
  return useQuery({
    queryKey: queryKeys.workbench.payloads(category),
    queryFn: () =>
      api.get<PayloadEntry[]>('/workbench/payloads', category ? { category } : undefined),
    staleTime: 5 * 60_000,
  });
}

// ------------------------------------------------------------------ exposure

export function useExposures(labId: string) {
  return useQuery({
    queryKey: queryKeys.workbench.exposures(labId),
    queryFn: () => api.get<Exposure[]>(`/labs/${labId}/exposures`),
  });
}

export function useCreateExposure(labId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      service_name: string;
      container_port: number;
      reason: string;
      ttl_minutes: number;
    }) => api.post<Exposure>(`/labs/${labId}/exposures`, input),
    onSuccess: (exposure) => {
      void client.invalidateQueries({ queryKey: queryKeys.workbench.exposures(labId) });
      // Says what actually happened: the port is not live until the restart,
      // and pretending otherwise would send the user to a dead URL.
      toast.warning(
        'Exposure created',
        exposure.restart_required
          ? `Restart the lab to open ${exposure.url}. It closes at ${new Date(exposure.expires_at).toLocaleString()}.`
          : `Reachable at ${exposure.url}.`,
      );
    },
  });
}

export function useRevokeExposure(labId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (exposureId: string) => api.delete(`/exposures/${exposureId}`),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.workbench.exposures(labId) });
      toast.success('Exposure revoked');
    },
  });
}
