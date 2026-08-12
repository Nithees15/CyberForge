// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Hooks for dashboard, system, containers, networks, storage, plugins, users. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  AIStatus,
  AuditLogEntry,
  AuditStats,
  ContainerDetail,
  ContainerLogs,
  ContainerSummary,
  DashboardSummary,
  DockerInfo,
  FirewallRule,
  ImageSummary,
  Marketplace,
  MessageResponse,
  Network,
  NetworkDetail,
  NetworkTopology,
  Notification,
  Page,
  Plugin,
  PluginRuntime,
  Report,
  ResourceAvailability,
  ResourceSnapshot,
  StorageObject,
  StorageUsage,
  SystemInfo,
  User,
  UserDetail,
  UserStats,
  VolumeSummary,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast } from '@/lib/stores';

// =========================================================== dashboard

/**
 * Dashboard data.
 *
 * Polled every 15s while the tab is visible. `refetchIntervalInBackground` is
 * deliberately false — polling a hidden tab burns the user's CPU and the
 * server's, for a screen nobody is looking at.
 */
export function useDashboard() {
  return useQuery({
    queryKey: queryKeys.dashboard.summary(),
    queryFn: () => api.get<DashboardSummary>('/dashboard'),
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
    staleTime: 10_000,
  });
}

export function useSystemInfo() {
  return useQuery({
    queryKey: queryKeys.system.info(),
    queryFn: () => api.get<SystemInfo>('/system/info'),
    staleTime: 5 * 60_000,
  });
}

export function useResources(options: { refetchInterval?: number } = {}) {
  return useQuery({
    queryKey: queryKeys.system.resources(),
    queryFn: () => api.get<ResourceSnapshot>('/system/resources'),
    refetchInterval: options.refetchInterval ?? 10_000,
    refetchIntervalInBackground: false,
    staleTime: 5_000,
  });
}

export function useResourceAvailability() {
  return useQuery({
    queryKey: queryKeys.system.availability(),
    queryFn: () => api.get<ResourceAvailability>('/system/resources/availability'),
    staleTime: 15_000,
  });
}

export function useUpdateInfo() {
  return useQuery({
    queryKey: queryKeys.system.updates(),
    queryFn: () =>
      api.get<{
        current_version: string;
        latest_version: string | null;
        update_available: boolean;
        check_performed: boolean;
        notes: string | null;
      }>('/system/updates'),
    staleTime: Infinity,
  });
}

// ============================================================= docker

export function useDockerInfo() {
  return useQuery({
    queryKey: queryKeys.docker.info(),
    queryFn: () => api.get<DockerInfo>('/docker/info'),
    staleTime: 20_000,
  });
}

export function useContainers(filters: { all?: boolean; managed_only?: boolean; lab_id?: string } = {}) {
  return useQuery({
    queryKey: queryKeys.containers.list(filters),
    queryFn: () => api.get<ContainerSummary[]>('/containers', filters as Record<string, unknown>),
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
  });
}

export function useContainer(containerId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.containers.detail(containerId ?? ''),
    queryFn: () => api.get<ContainerDetail>(`/containers/${containerId}`),
    enabled: Boolean(containerId),
    // The list polls every 15s but the detail page did not poll at all, so the
    // two disagreed: leave a container page open and its state, restart count
    // and exit code stayed frozen at page-load values forever. A crash-looping
    // container went on reading `running`, and the console stayed enabled
    // against a dead process.
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
  });
}

export function useContainerLogs(containerId: string | undefined, tail = 200, live = false) {
  return useQuery({
    queryKey: queryKeys.containers.logs(containerId ?? '', tail),
    queryFn: () => api.get<ContainerLogs>(`/containers/${containerId}/logs`, { tail }),
    enabled: Boolean(containerId),
    refetchInterval: live ? 5_000 : false,
    refetchIntervalInBackground: false,
  });
}

export function useContainerAction() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, action }: { containerId: string; action: 'start' | 'stop' | 'restart' }) =>
      api.post<ContainerDetail>(`/containers/${containerId}/${action}`),
    onSuccess: (_container, { action }) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.containers.all });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.all });
      toast.success(`Container ${action}ed`);
    },
  });
}

export function useRemoveContainer() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ containerId, force = false }: { containerId: string; force?: boolean }) =>
      api.delete<MessageResponse>(`/containers/${containerId}`, { force }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.containers.all });
      toast.success('Container removed');
    },
  });
}

export function useImages() {
  return useQuery({
    queryKey: queryKeys.docker.images(),
    queryFn: () => api.get<ImageSummary[]>('/images'),
  });
}

export function useVolumes(managedOnly = false) {
  return useQuery({
    queryKey: queryKeys.docker.volumes(managedOnly),
    queryFn: () => api.get<VolumeSummary[]>('/volumes', { managed_only: managedOnly }),
  });
}

// =========================================================== networks

export function useNetworks(filters: { page?: number; page_size?: number; q?: string } = {}) {
  return useQuery({
    queryKey: queryKeys.networks.list(filters),
    queryFn: () => api.get<Page<Network>>('/networks', filters as Record<string, unknown>),
  });
}

export function useNetwork(networkId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.networks.detail(networkId ?? ''),
    queryFn: () => api.get<NetworkDetail>(`/networks/${networkId}`),
    enabled: Boolean(networkId),
  });
}

export function useTopology(labId?: string) {
  return useQuery({
    queryKey: queryKeys.networks.topology(labId),
    queryFn: () => api.get<NetworkTopology>('/networks/topology', labId ? { lab_id: labId } : undefined),
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
  });
}

export function useCreateNetwork() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Record<string, unknown>) => api.post<Network>('/networks', input),
    onSuccess: (network) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.networks.all });
      toast.success('Network created', `'${network.name}' is ${network.isolation_level}.`);
    },
  });
}

export function useDeleteNetwork() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ networkId, force = false }: { networkId: string; force?: boolean }) =>
      api.delete<MessageResponse>(`/networks/${networkId}`, { force }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.networks.all });
      toast.success('Network deleted');
    },
  });
}

export function useFirewallRules(networkId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.networks.rules(networkId ?? ''),
    queryFn: () => api.get<FirewallRule[]>(`/networks/${networkId}/rules`),
    enabled: Boolean(networkId),
  });
}

export function useCreateFirewallRule(networkId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Record<string, unknown>) =>
      api.post<FirewallRule>(`/networks/${networkId}/rules`, input),
    onSuccess: (rule) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.networks.detail(networkId) });
      toast.success(
        'Firewall rule added',
        rule.enforcement === 'advisory'
          ? 'Recorded as advisory — this network is routed, so the rule is not packet-enforced.'
          : 'Enforced by network isolation.',
      );
    },
  });
}

// ============================================================ storage

// `useStorageObjects` lives in `use-control.ts`. Two definitions shared this
// key with different options, and the one the Storage page imported was the one
// *without* `placeholderData` — so the object table blanked completely on every
// filter change instead of holding the previous page.

export function useStorageUsage() {
  return useQuery({
    queryKey: queryKeys.storage.usage(),
    queryFn: () => api.get<StorageUsage>('/storage/usage'),
    staleTime: 30_000,
  });
}

export function useUploadFile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ file, kind = 'upload', labId }: { file: File; kind?: string; labId?: string }) => {
      const form = new FormData();
      form.append('file', file);
      form.append('kind', kind);
      if (labId) form.append('lab_id', labId);
      return api.upload<StorageObject>('/storage/upload', form);
    },
    onSuccess: (object) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.storage.all });
      toast.success('File uploaded', `${object.filename} (${object.size_human})`);
    },
  });
}

export function useDeleteStorageObject() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ objectId, hard = false }: { objectId: string; hard?: boolean }) =>
      api.delete<MessageResponse>(`/storage/${objectId}`, { hard }),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.storage.all });
      toast.success(result.message, result.detail ?? undefined);
    },
  });
}

// ============================================================ reports

export function useReports(filters: Record<string, unknown> = {}) {
  return useQuery({
    queryKey: queryKeys.reports.list(filters),
    queryFn: () => api.get<Page<Report>>('/reports', filters),
  });
}

export function useReport(reportId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.reports.detail(reportId ?? ''),
    queryFn: () => api.get<Report>(`/reports/${reportId}`),
    enabled: Boolean(reportId),
  });
}

export function useGenerateReport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Record<string, unknown>) => api.post<Report>('/reports', input),
    onSuccess: (report) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.reports.all });
      toast.success('Report generated', `${report.title} (${report.format})`);
    },
  });
}

export function useDeleteReport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (reportId: string) => api.delete<MessageResponse>(`/reports/${reportId}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.reports.all });
      toast.success('Report deleted');
    },
  });
}

// ============================================================ plugins

export function usePlugins(filters: Record<string, unknown> = {}) {
  return useQuery({
    queryKey: queryKeys.plugins.list(filters),
    queryFn: () => api.get<Page<Plugin>>('/plugins', filters),
  });
}

export function usePluginRuntime() {
  return useQuery({
    queryKey: queryKeys.plugins.runtime(),
    queryFn: () => api.get<PluginRuntime>('/plugins/runtime'),
    staleTime: 60_000,
  });
}

export function useMarketplace() {
  return useQuery({
    queryKey: queryKeys.plugins.marketplace(),
    queryFn: () => api.get<Marketplace>('/plugins/marketplace'),
  });
}

export function useInstallPlugin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ directory, enable = false }: { directory: string; enable?: boolean }) =>
      api.post<Plugin>('/plugins', { directory, enable }),
    onSuccess: (plugin) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.plugins.all });
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.templates() });
      toast.success('Plugin installed', `${plugin.name} v${plugin.version}. Enable it to load its code.`);
    },
  });
}

export function useTogglePlugin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ pluginId, enabled }: { pluginId: string; enabled: boolean }) =>
      api.post<{ plugin: Plugin; restart_required: boolean; message: string }>(
        `/plugins/${pluginId}/toggle`,
        { enabled },
      ),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.plugins.all });
      void queryClient.invalidateQueries({ queryKey: queryKeys.labs.templates() });
      if (result.restart_required) {
        toast.warning('Plugin disabled', result.message);
      } else {
        toast.success(result.message);
      }
    },
  });
}

export function useRemovePlugin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (pluginId: string) => api.delete<MessageResponse>(`/plugins/${pluginId}`),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.plugins.all });
      toast.success(result.message, result.detail ?? undefined);
    },
  });
}

// ============================================================== users

export function useUsers(filters: Record<string, unknown> = {}) {
  return useQuery({
    queryKey: queryKeys.users.list(filters),
    queryFn: () => api.get<Page<User>>('/users', filters),
  });
}

export function useUserStats() {
  return useQuery({
    queryKey: queryKeys.users.stats(),
    queryFn: () => api.get<UserStats>('/users/stats'),
  });
}

export function useCreateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Record<string, unknown>) => api.post<UserDetail>('/users', input),
    onSuccess: (user) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.users.all });
      toast.success('User created', `${user.username} (${user.role})`);
    },
  });
}

export function useUpdateUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, input }: { userId: string; input: Record<string, unknown> }) =>
      api.patch<UserDetail>(`/users/${userId}`, input),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.users.all });
      toast.success('User updated');
    },
  });
}

export function useDeleteUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) => api.delete<MessageResponse>(`/users/${userId}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.users.all });
      toast.success('User deleted');
    },
  });
}

// ====================================================== notifications

export function useNotifications(unreadOnly = false) {
  return useQuery({
    queryKey: queryKeys.notifications.list(unreadOnly),
    queryFn: () => api.get<Notification[]>('/notifications', { unread_only: unreadOnly }),
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  });
}

export function useUnreadCount() {
  return useQuery({
    queryKey: queryKeys.notifications.unreadCount(),
    queryFn: () => api.get<{ count: number }>('/notifications/unread-count'),
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  });
}

export function useMarkNotificationRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (notificationId: string) =>
      api.post<Notification>(`/notifications/${notificationId}/read`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: queryKeys.notifications.all }),
  });
}

export function useMarkAllRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<MessageResponse>('/notifications/read-all'),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: queryKeys.notifications.all }),
  });
}

// ============================================================== audit

export function useAuditLog(filters: Record<string, unknown> = {}) {
  return useQuery({
    queryKey: queryKeys.audit.list(filters),
    queryFn: () => api.get<Page<AuditLogEntry>>('/audit', filters),
    placeholderData: (previous) => previous,
  });
}

export function useAuditStats() {
  return useQuery({
    queryKey: queryKeys.audit.stats(),
    queryFn: () => api.get<AuditStats>('/audit/stats'),
  });
}

// ================================================================= AI

/**
 * AI capability discovery.
 *
 * Always reports `enabled: false` in v1. The UI uses this to hide AI navigation
 * entirely rather than render controls that would fail (ADR-0018).
 */
export function useAIStatus() {
  return useQuery({
    queryKey: queryKeys.ai.status(),
    queryFn: () => api.get<AIStatus>('/ai/status'),
    staleTime: Infinity,
  });
}
