// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** MFA, teams, quotas, custom roles, webhooks, jobs and image-scan hooks. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  AuditChainVerification,
  CustomRole,
  IdentityProvider,
  ImageScan,
  Job,
  JobQueueStats,
  MessageResponse,
  MfaEnrolment,
  MfaStatus,
  Page,
  Quota,
  SSOProviderSummary,
  SessionPolicy,
  Team,
  TeamMember,
  Webhook,
  WebhookCreated,
  WebhookDelivery,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast } from '@/lib/stores';

// ----------------------------------------------------------------------- MFA

export function useMfaStatus() {
  return useQuery({
    queryKey: queryKeys.mfa.status(),
    queryFn: () => api.get<MfaStatus>('/auth/mfa'),
  });
}

/**
 * Begin TOTP enrolment.
 *
 * The response is the only time the secret and the recovery codes exist in a
 * readable form, so the caller must render them before navigating away.
 */
export function useBeginMfaEnrolment() {
  return useMutation({
    mutationFn: (label?: string) =>
      api.post<MfaEnrolment>('/auth/mfa/enrol', { label: label ?? null }),
  });
}

export function useConfirmMfaEnrolment() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (code: string) => api.post<MfaStatus>('/auth/mfa/confirm', { code }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.mfa.all });
      toast.success(
        'Two-factor authentication enabled',
        'You will be asked for a code the next time you sign in.',
      );
    },
  });
}

export function useRegenerateRecoveryCodes() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (code: string) => api.post<string[]>('/auth/mfa/recovery-codes', { code }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.mfa.all });
      toast.warning(
        'New recovery codes issued',
        'Every previously issued code has stopped working. Store the new set now.',
      );
    },
  });
}

export function useDisableMfa() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (code: string) => api.post<MessageResponse>('/auth/mfa/disable', { code }),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.mfa.all });
      toast.warning(response.message, response.detail ?? undefined);
    },
  });
}

// ----------------------------------------------------------------------- SSO

/** Unauthenticated — used by the login screen to render provider buttons. */
export function useSSOProviders() {
  return useQuery({
    queryKey: queryKeys.sso.providers(),
    queryFn: () => api.get<SSOProviderSummary[]>('/auth/sso/providers'),
    staleTime: 300_000,
    retry: false, // a failure here just means "no SSO", not an outage
  });
}

export function useIdentityProviders() {
  return useQuery({
    queryKey: queryKeys.sso.identityProviders(),
    queryFn: () => api.get<IdentityProvider[]>('/admin/identity-providers'),
  });
}

export function useTestIdentityProvider() {
  return useMutation({
    mutationFn: (providerId: string) =>
      api.post<MessageResponse>(`/admin/identity-providers/${providerId}/test`, {}),
    onSuccess: (response) => toast.success(response.message, response.detail ?? undefined),
    onError: (error: Error) => toast.error('Discovery failed', error.message),
  });
}

// --------------------------------------------------------------------- teams

export function useTeams() {
  return useQuery({
    queryKey: queryKeys.teams.list(),
    queryFn: () => api.get<Team[]>('/teams'),
  });
}

export function useTeamMembers(teamId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.teams.members(teamId ?? ''),
    queryFn: () => api.get<TeamMember[]>(`/teams/${teamId}/members`),
    enabled: Boolean(teamId),
  });
}

export function useCreateTeam() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      name: string;
      description?: string | null;
      max_labs?: number | null;
      max_running_labs?: number | null;
      max_memory_mb?: number | null;
    }) => api.post<Team>('/teams', input),
    onSuccess: (team) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.teams.all });
      toast.success(`Team "${team.name}" created`);
    },
  });
}

export function useDeleteTeam() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (teamId: string) => api.delete<MessageResponse>(`/teams/${teamId}`),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.teams.all });
      toast.success(response.message);
    },
  });
}

export function useAddTeamMember(teamId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { user_id: string; team_role?: 'owner' | 'member' }) =>
      api.post<TeamMember>(`/teams/${teamId}/members`, input),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.teams.all });
      toast.success('Member added');
    },
  });
}

export function useRemoveTeamMember(teamId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) =>
      api.delete<MessageResponse>(`/teams/${teamId}/members/${userId}`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.teams.all }),
  });
}

// -------------------------------------------------------------------- quotas

export function useMyQuota() {
  return useQuery({
    queryKey: queryKeys.quotas.me(),
    queryFn: () => api.get<Quota>('/quotas/me'),
  });
}

export function useUserQuota(userId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.quotas.user(userId ?? ''),
    queryFn: () => api.get<Quota>(`/quotas/users/${userId}`),
    enabled: Boolean(userId),
  });
}

export function useSetUserQuota(userId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      max_labs?: number | null;
      max_running_labs?: number | null;
      max_memory_mb?: number | null;
    }) => api.put<Quota>(`/quotas/users/${userId}`, input),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.quotas.all });
      toast.success('Quota updated');
    },
  });
}

// --------------------------------------------------------------- custom roles

export function useCustomRoles() {
  return useQuery({
    queryKey: queryKeys.roles.custom(),
    queryFn: () => api.get<CustomRole[]>('/roles/custom'),
  });
}

export function useCreateCustomRole() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { name: string; description?: string | null; permissions: string[] }) =>
      api.post<CustomRole>('/roles/custom', input),
    onSuccess: (role) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.roles.all });
      toast.success(`Role "${role.name}" created`);
    },
    onError: (error: Error) => toast.error('Could not create the role', error.message),
  });
}

export function useDeleteCustomRole() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (roleId: string) => api.delete<MessageResponse>(`/roles/custom/${roleId}`),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.roles.all });
      toast.success(response.message);
    },
  });
}

export function useEffectivePermissions(userId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.roles.effective(userId ?? ''),
    queryFn: () => api.get<string[]>(`/users/${userId}/effective-permissions`),
    enabled: Boolean(userId),
  });
}

export function useGrantRole(userId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { role_id: string; expires_at?: string | null; reason?: string }) =>
      api.post<MessageResponse>(`/users/${userId}/roles`, input),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.roles.all });
      toast.success(response.message);
    },
  });
}

export function useRevokeRole(userId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (roleId: string) =>
      api.delete<MessageResponse>(`/users/${userId}/roles/${roleId}`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.roles.all }),
  });
}

// ------------------------------------------------------------------ webhooks

export function useWebhooks() {
  return useQuery({
    queryKey: queryKeys.webhooks.list(),
    queryFn: () => api.get<Webhook[]>('/webhooks'),
  });
}

export function useWebhookEvents() {
  return useQuery({
    queryKey: queryKeys.webhooks.events(),
    queryFn: () => api.get<string[]>('/webhooks/events'),
    staleTime: Infinity, // the catalogue is a code constant
  });
}

export function useWebhookDeliveries(webhookId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.webhooks.deliveries(webhookId ?? ''),
    queryFn: () => api.get<WebhookDelivery[]>(`/webhooks/${webhookId}/deliveries`),
    enabled: Boolean(webhookId),
  });
}

export function useCreateWebhook() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      name: string;
      url: string;
      events: string[];
      headers?: Record<string, string>;
    }) => api.post<WebhookCreated>('/webhooks', input),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.webhooks.all }),
  });
}

export function useUpdateWebhook() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...input }: { id: string; enabled?: boolean; events?: string[] }) =>
      api.patch<Webhook>(`/webhooks/${id}`, input),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.webhooks.all }),
  });
}

export function useTestWebhook() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (webhookId: string) =>
      api.post<MessageResponse>(`/webhooks/${webhookId}/test`, {}),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.webhooks.all });
      const succeeded = response.message.includes('succeeded');
      toast[succeeded ? 'success' : 'error'](response.message, response.detail ?? undefined);
    },
  });
}

export function useDeleteWebhook() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (webhookId: string) => api.delete<MessageResponse>(`/webhooks/${webhookId}`),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.webhooks.all });
      toast.success(response.message);
    },
  });
}

// ---------------------------------------------------------------------- jobs

export function useJobStats(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: queryKeys.jobs.stats(),
    queryFn: () => api.get<JobQueueStats>('/jobs/stats'),
    // Only polls while the operations page is open — an idle server must not
    // be kept busy by a background tab (ADR-0009).
    refetchInterval: options.enabled === false ? false : 10_000,
    enabled: options.enabled ?? true,
  });
}

export function useJobs(filters: { status?: string; kind?: string; page?: number } = {}) {
  return useQuery({
    queryKey: queryKeys.jobs.list(filters),
    queryFn: () => api.get<Page<Job>>('/jobs', filters),
    placeholderData: (previous) => previous,
  });
}

export function useRetryJob() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => api.post<Job>(`/jobs/${jobId}/retry`, {}),
    onSuccess: (job) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.jobs.all });
      toast.success(`Job "${job.kind}" re-queued`);
    },
  });
}

export function useCancelJob() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => api.post<Job>(`/jobs/${jobId}/cancel`, {}),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.jobs.all }),
  });
}

// -------------------------------------------------------------- image scans

export function useImageScans(reference?: string) {
  return useQuery({
    queryKey: queryKeys.scans.list(reference),
    queryFn: () => api.get<ImageScan[]>('/scans', reference ? { reference } : {}),
  });
}

export function useScanImage() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { reference: string; force?: boolean }) =>
      api.post<ImageScan>('/scans', input),
    onSuccess: (scan) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.scans.all });
      if (scan.status === 'unavailable') {
        toast.warning('No scanner available', scan.status_message ?? undefined);
      } else if (scan.critical_count > 0) {
        toast.error(
          `${scan.critical_count} critical vulnerabilities in ${scan.reference}`,
          `${scan.total_count} total findings.`,
        );
      } else {
        toast.success(`${scan.reference} scanned`, `${scan.total_count} findings.`);
      }
    },
  });
}

// ------------------------------------------------------------------ security

export function useAuditChainVerification(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: queryKeys.audit.chain(),
    queryFn: () => api.get<AuditChainVerification>('/audit/verify'),
    // Recomputing the whole chain is not free, so it runs on demand only.
    enabled: options.enabled ?? false,
    staleTime: 60_000,
  });
}

export function useSessionPolicy() {
  return useQuery({
    queryKey: queryKeys.system.sessionPolicy(),
    queryFn: () => api.get<SessionPolicy>('/security/session-policy'),
    staleTime: 300_000,
  });
}
