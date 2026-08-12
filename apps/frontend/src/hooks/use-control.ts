// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Hooks for the control surfaces the UI previously could not reach.
 *
 * Everything here maps one-to-one onto an existing API endpoint. Grouped by
 * resource rather than by page, because several pages use the same mutations.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  RegistrySearchResponse,
  RegistryTagsResponse,
  ApiKeyCreated,
  ApiKeyResponse,
  ContainerStats,
  ExecResult,
  ImageInfo,
  Job,
  LabService,
  LabServiceInput,
  LabTemplate,
  MessageResponse,
  Network,
  NetworkRule,
  Page,
  Plugin,
  StorageObject,
  ResourceSample,
  StorageStatus,
  SystemSetting,
  UpdateInfo,
  UserDetail,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast } from '@/lib/stores';

// ======================================================== lab services

function invalidateLab(client: ReturnType<typeof useQueryClient>, labId: string) {
  void client.invalidateQueries({ queryKey: queryKeys.labs.detail(labId) });
  void client.invalidateQueries({ queryKey: queryKeys.labs.lists() });
}

export function useAddLabService(labId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: LabServiceInput) =>
      api.post<LabService>(`/labs/${labId}/services`, input),
    onSuccess: (service) => {
      invalidateLab(client, labId);
      toast.success(`Service "${service.name}" added`);
    },
    onError: (error: Error) => toast.error('Could not add the service', error.message),
  });
}

export function useUpdateLabService(labId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ serviceId, input }: { serviceId: string; input: Partial<LabServiceInput> }) =>
      api.patch<LabService>(`/labs/${labId}/services/${serviceId}`, input),
    onSuccess: (service) => {
      invalidateLab(client, labId);
      toast.success(`Service "${service.name}" updated`);
    },
    onError: (error: Error) => toast.error('Could not save the service', error.message),
  });
}

export function useDeleteLabService(labId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (serviceId: string) =>
      api.delete<MessageResponse>(`/labs/${labId}/services/${serviceId}`),
    onSuccess: (response) => {
      invalidateLab(client, labId);
      toast.success(response.message);
    },
  });
}

// ---------------------------------------------------------- lab portability

export function useRestoreLab() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (labId: string) => api.post<unknown>(`/labs/${labId}/restore`, {}),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.labs.all });
      toast.success('Lab restored from the archive');
    },
  });
}

export function useSaveAsTemplate() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      name: string;
      description?: string | null;
      lab_id: string;
      category?: string;
      difficulty?: string;
    }) => api.post<LabTemplate>('/labs/templates', input),
    onSuccess: (template) => {
      void client.invalidateQueries({ queryKey: queryKeys.labs.all });
      toast.success(`Template "${template.name}" saved`);
    },
    onError: (error: Error) => toast.error('Could not save the template', error.message),
  });
}

// `useLabStateMachine` lives in `use-labs.ts`. There were two of them on the
// same query key with *different* result types — this one omitted
// `editable_statuses` and `deletable_statuses`, so a component importing it
// read the shared cache entry through a type that under-described the data it
// actually held. One key, one shape.

/**
 * Run a lifecycle action on any lab.
 *
 * `useLabAction` closes over a single lab id, which suits a detail page but not
 * the command palette, where the target is chosen per invocation. One hook
 * instance retargeted per call also keeps the rules of hooks satisfied as the
 * lab list changes length.
 */
export function useLabActionAnywhere() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ labId, action }: { labId: string; action: string }) =>
      api.post<{ lab: { name: string; status: string } }>(`/labs/${labId}/actions/${action}`, {
        force: false,
      }),
    onSuccess: (result, variables) => {
      void client.invalidateQueries({ queryKey: queryKeys.labs.all });
      void client.invalidateQueries({ queryKey: queryKeys.containers.all });
      void client.invalidateQueries({ queryKey: queryKeys.dashboard.all });
      toast.success(`${result.lab.name} is now ${result.lab.status}`, `Action: ${variables.action}`);
    },
    onError: (error: Error) => toast.error('Action failed', error.message),
  });
}

// ============================================================= own profile

export function useMyProfile() {
  return useQuery({
    queryKey: [...queryKeys.users.all, 'me'],
    queryFn: () => api.get<UserDetail>('/users/me'),
  });
}

export function useUpdateMyProfile() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: { full_name?: string | null; bio?: string | null; email?: string }) =>
      api.patch<UserDetail>('/users/me', input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.users.all });
      void client.invalidateQueries({ queryKey: queryKeys.auth.me() });
      toast.success('Profile updated');
    },
    onError: (error: Error) => toast.error('Could not update your profile', error.message),
  });
}

export function useUpdateTeam() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ teamId, input }: { teamId: string; input: Record<string, unknown> }) =>
      api.patch<unknown>(`/teams/${teamId}`, input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.teams.all });
      toast.success('Team updated');
    },
  });
}

export function useDeleteNotification() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (notificationId: string) =>
      api.delete<MessageResponse>(`/notifications/${notificationId}`),
    onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.notifications.all }),
  });
}

// ============================================================ containers

/**
 * Run a command inside a container.
 *
 * Disabled by default server-side (`CYBERFORGE_DOCKER_EXEC_ENABLED`): exec into
 * a lab container is a legitimate operator tool and a legitimate attack, so it
 * is opt-in rather than on by default.
 */
export function useExec(containerId: string) {
  return useMutation({
    mutationFn: (input: { command: string[]; workdir?: string | null; user?: string | null }) =>
      api.post<ExecResult>(`/containers/${containerId}/exec`, input),
    // The console renders each failure as an entry in its own output pane, so
    // the global fallback toast would be a duplicate — and a command that
    // legitimately exits non-zero should not raise a platform-level alert.
    meta: { silentError: true },
  });
}

export function useContainerStats(containerId: string | undefined, live: boolean) {
  return useQuery({
    queryKey: queryKeys.containers.stats(containerId ?? ''),
    queryFn: () => api.get<ContainerStats>(`/containers/${containerId}/stats`),
    enabled: Boolean(containerId),
    // Only while the panel is open — a background tab must not keep polling.
    refetchInterval: live ? 3000 : false,
  });
}

// ================================================================ images

/**
 * Search the public registry.
 *
 * `reachable: false` is data, not an error — the platform is expected to run
 * offline, so the component says "search is unavailable" and the plain text
 * field keeps working. `retry: false` for the same reason: retrying a search on
 * a disconnected machine only delays that message.
 */
export function useImageSearch(query: string) {
  return useQuery({
    queryKey: queryKeys.docker.search(query),
    queryFn: () => api.get<RegistrySearchResponse>('/images/search', { q: query }),
    enabled: query.trim().length > 0,
    staleTime: 10 * 60_000,
    retry: false,
  });
}

export function useImageTags(repository: string | null) {
  return useQuery({
    queryKey: queryKeys.docker.tags(repository ?? ''),
    queryFn: () => api.get<RegistryTagsResponse>('/images/tags', { repository }),
    enabled: Boolean(repository),
    staleTime: 10 * 60_000,
    retry: false,
  });
}

export function usePullImage() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (reference: string) => api.post<ImageInfo>('/images/pull', { reference }),
    onSuccess: (image) => {
      void client.invalidateQueries({ queryKey: queryKeys.docker.all });
      toast.success(`Pulled ${image.tags?.[0] ?? 'image'}`);
    },
    onError: (error: Error) => toast.error('Pull failed', error.message),
  });
}

export function useDeleteImage() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ imageId, force }: { imageId: string; force?: boolean }) =>
      api.delete<MessageResponse>(`/images/${encodeURIComponent(imageId)}`, { force }),
    onSuccess: (response) => {
      void client.invalidateQueries({ queryKey: queryKeys.docker.all });
      toast.success(response.message);
    },
    onError: (error: Error) => toast.error('Could not remove the image', error.message),
  });
}

export function useDeleteVolume() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, force }: { name: string; force?: boolean }) =>
      api.delete<MessageResponse>(`/volumes/${encodeURIComponent(name)}`, { force }),
    onSuccess: (response) => {
      void client.invalidateQueries({ queryKey: queryKeys.docker.all });
      toast.success(response.message);
    },
    onError: (error: Error) => toast.error('Could not remove the volume', error.message),
  });
}

/** Reclaims disk. Destructive and irreversible, so callers must confirm first. */
export function usePrune() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (resource: 'containers' | 'images' | 'volumes' | 'networks') =>
      api.post<{ removed: string[]; reclaimed_bytes: number }>(`/docker/prune/${resource}`, {}),
    onSuccess: (result) => {
      void client.invalidateQueries({ queryKey: queryKeys.docker.all });
      toast.success(
        `Removed ${result.removed.length} item(s)`,
        `${(result.reclaimed_bytes / 1024 / 1024).toFixed(1)} MB reclaimed`,
      );
    },
  });
}

// ============================================================== networks

export function useUpdateNetwork() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ networkId, input }: { networkId: string; input: Record<string, unknown> }) =>
      api.patch<Network>(`/networks/${networkId}`, input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.networks.all });
      toast.success('Network updated');
    },
  });
}

export function useProvisionNetwork() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (networkId: string) => api.post<Network>(`/networks/${networkId}/provision`, {}),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.networks.all });
      toast.success('Network provisioned in Docker');
    },
    onError: (error: Error) => toast.error('Could not provision', error.message),
  });
}

export function useEffectiveRules(networkId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.networks.effectiveRules(networkId ?? ''),
    queryFn: () => api.get<NetworkRule[]>(`/networks/${networkId}/rules/effective`),
    enabled: Boolean(networkId),
  });
}

export function useUpdateNetworkRule(networkId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ ruleId, input }: { ruleId: string; input: Record<string, unknown> }) =>
      api.patch<NetworkRule>(`/networks/${networkId}/rules/${ruleId}`, input),
    onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.networks.all }),
  });
}

export function useDeleteNetworkRule(networkId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (ruleId: string) =>
      api.delete<MessageResponse>(`/networks/${networkId}/rules/${ruleId}`),
    onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.networks.all }),
  });
}

// =============================================================== storage

export function useStorageObjects(filters: Record<string, unknown> = {}) {
  return useQuery({
    queryKey: queryKeys.storage.list(filters),
    queryFn: () => api.get<Page<StorageObject>>('/storage', filters),
    placeholderData: (previous) => previous,
  });
}

export function useStorageStatus() {
  return useQuery({
    queryKey: queryKeys.storage.status(),
    queryFn: () => api.get<StorageStatus>('/storage/status'),
  });
}



/**
 * Mint a time-limited direct URL.
 *
 * Useful for handing an artefact to something that cannot send an access token.
 * The link carries its own authority, so the UI states the expiry plainly.
 */
export function usePresignObject() {
  return useMutation({
    mutationFn: ({ objectId, expiresIn }: { objectId: string; expiresIn?: number }) =>
      api.post<{ url: string; expires_at: string }>(`/storage/${objectId}/presign`, {
        expires_in_seconds: expiresIn ?? 3600,
      }),
  });
}


// ============================================================= API keys

export function useApiKeys() {
  return useQuery({
    queryKey: queryKeys.users.apiKeys(),
    queryFn: () => api.get<ApiKeyResponse[]>('/users/me/api-keys'),
  });
}

/** The plaintext key is in this response and nowhere else. */
export function useCreateApiKey() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: { name: string; expires_in_days?: number | null; scopes?: string[] }) =>
      api.post<ApiKeyCreated>('/users/me/api-keys', input),
    onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.users.apiKeys() }),
  });
}

export function useRevokeApiKey() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (keyId: string) => api.delete<MessageResponse>(`/users/me/api-keys/${keyId}`),
    onSuccess: (response) => {
      void client.invalidateQueries({ queryKey: queryKeys.users.apiKeys() });
      toast.success(response.message);
    },
  });
}

// ========================================================== user admin

export function useUser(userId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.users.detail(userId ?? ''),
    queryFn: () => api.get<UserDetail>(`/users/${userId}`),
    enabled: Boolean(userId),
  });
}

function invalidateUsers(client: ReturnType<typeof useQueryClient>) {
  void client.invalidateQueries({ queryKey: queryKeys.users.all });
}

export function useUnlockUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) => api.post<UserDetail>(`/users/${userId}/unlock`, {}),
    onSuccess: (user) => {
      invalidateUsers(client);
      toast.success(`${user.username} unlocked`);
    },
  });
}

export function useResetUserPassword() {
  return useMutation({
    mutationFn: ({ userId, password }: { userId: string; password: string }) =>
      api.post<MessageResponse>(`/users/${userId}/reset-password`, { new_password: password }),
    onSuccess: (response) =>
      toast.success(response.message, 'Every session for that account has been revoked.'),
    onError: (error: Error) => toast.error('Could not reset the password', error.message),
  });
}

export function useRestoreUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) => api.post<UserDetail>(`/users/${userId}/restore`, {}),
    onSuccess: (user) => {
      invalidateUsers(client);
      toast.success(`${user.username} restored`);
    },
  });
}

export function useResetUserMfa() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) => api.delete<MessageResponse>(`/auth/mfa/users/${userId}`),
    onSuccess: (response) => {
      invalidateUsers(client);
      toast.warning(response.message, response.detail ?? undefined);
    },
  });
}

// ======================================================== system config

export function useSystemSettings(category?: string) {
  return useQuery({
    queryKey: queryKeys.system.settings(category),
    queryFn: () => api.get<SystemSetting[]>('/system/settings', category ? { category } : {}),
  });
}

export function useUpdateSystemSetting() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ key, value }: { key: string; value: unknown }) =>
      api.put<SystemSetting>(`/system/settings/${key}`, { value }),
    onSuccess: (setting) => {
      void client.invalidateQueries({ queryKey: queryKeys.system.all });
      toast.success(`${setting.key} updated`);
    },
    onError: (error: Error) => toast.error('Could not update the setting', error.message),
  });
}

export function useResourceHistory(hours: number) {
  return useQuery({
    queryKey: queryKeys.system.history(hours),
    queryFn: () => api.get<ResourceSample[]>('/system/resources/history', { hours }),
  });
}

export function useUpdateInfo() {
  return useQuery({
    queryKey: queryKeys.system.updates(),
    queryFn: () => api.get<UpdateInfo>('/system/updates'),
    staleTime: 3_600_000,
  });
}

// ============================================================== plugins

export function usePlugin(pluginId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.plugins.detail(pluginId ?? ''),
    queryFn: () => api.get<Plugin>(`/plugins/${pluginId}`),
    enabled: Boolean(pluginId),
  });
}

export function useDiscoverPlugins() {
  return useQuery({
    queryKey: queryKeys.plugins.discover(),
    queryFn: () => api.get<Plugin[]>('/plugins/discover'),
  });
}

export function useUpdatePluginSettings(pluginId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (settings: Record<string, unknown>) =>
      api.put<Plugin>(`/plugins/${pluginId}/settings`, { settings }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.plugins.all });
      toast.success('Plugin settings saved');
    },
  });
}

export function useCheckPluginUpdate() {
  return useMutation({
    mutationFn: (pluginId: string) =>
      api.post<{ update_available: boolean; latest_version: string | null }>(
        `/plugins/${pluginId}/check-update`,
        {},
      ),
    onSuccess: (result) =>
      result.update_available
        ? toast.info(`Update available: ${result.latest_version}`)
        : toast.success('Already up to date'),
  });
}

export function useUpdatePlugin() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (pluginId: string) => api.post<Plugin>(`/plugins/${pluginId}/update`, {}),
    onSuccess: (plugin) => {
      void client.invalidateQueries({ queryKey: queryKeys.plugins.all });
      toast.success(`Updated to ${plugin.version}`);
    },
  });
}

// ================================================== identity providers

export function useCreateIdentityProvider() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: Record<string, unknown>) =>
      api.post<unknown>('/admin/identity-providers', input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.sso.all });
      toast.success('Identity provider added', 'Test discovery before enabling it.');
    },
    onError: (error: Error) => toast.error('Could not add the provider', error.message),
  });
}

export function useUpdateIdentityProvider() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ providerId, input }: { providerId: string; input: Record<string, unknown> }) =>
      api.patch<unknown>(`/admin/identity-providers/${providerId}`, input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.sso.all });
      toast.success('Identity provider updated');
    },
  });
}

export function useDeleteIdentityProvider() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (providerId: string) =>
      api.delete<MessageResponse>(`/admin/identity-providers/${providerId}`),
    onSuccess: (response) => {
      void client.invalidateQueries({ queryKey: queryKeys.sso.all });
      toast.success(response.message);
    },
  });
}

export function useUpdateCustomRole() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ roleId, input }: { roleId: string; input: Record<string, unknown> }) =>
      api.patch<unknown>(`/roles/custom/${roleId}`, input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.roles.all });
      toast.success('Role updated');
    },
    onError: (error: Error) => toast.error('Could not update the role', error.message),
  });
}

// ================================================================= jobs

export function useJob(jobId: string | undefined) {
  return useQuery({
    queryKey: [...queryKeys.jobs.all, 'detail', jobId ?? ''],
    queryFn: () => api.get<Job>(`/jobs/${jobId}`),
    enabled: Boolean(jobId),
  });
}

export function useQueueScanAsync() {
  return useMutation({
    mutationFn: (input: { reference: string; force?: boolean }) =>
      api.post<MessageResponse>('/scans/async', input),
    onSuccess: (response) => toast.success(response.message, response.detail ?? undefined),
  });
}
