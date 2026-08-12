// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Authentication hooks and session bootstrap. */

import { useCallback, useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  CurrentUser,
  LoginRequest,
  MessageResponse,
  PermissionMatrix,
  SessionInfo,
  TokenResponse,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast, useAuthStore } from '@/lib/stores';

/**
 * Restore a session on page load.
 *
 * The access token is memory-only, so a reload always starts unauthenticated.
 * This attempts one silent refresh using the httpOnly cookie; failure simply
 * means "not signed in" and is not an error worth surfacing.
 */
export function useSessionBootstrap(): { isInitializing: boolean } {
  const { setSession, clearSession, finishInitializing, isInitializing } = useAuthStore();

  useEffect(() => {
    let cancelled = false;

    void (async () => {
      try {
        const tokens = await api.post<TokenResponse>('/auth/refresh', {}, { skipAuthRetry: true });
        api.setAccessToken(tokens.access_token);
        const user = await api.get<CurrentUser>('/auth/me');
        if (!cancelled) setSession(user, tokens.access_token);
      } catch {
        if (!cancelled) {
          clearSession();
          finishInitializing();
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [setSession, clearSession, finishInitializing]);

  // When a refresh eventually fails mid-session, drop the user cleanly rather
  // than leaving a half-authenticated shell rendering 401s.
  useEffect(() => {
    api.onUnauthorized(() => {
      clearSession();
      toast.warning('Session expired', 'Please sign in again.');
    });
    return () => api.onUnauthorized(null);
  }, [clearSession]);

  return { isInitializing };
}

export function useLogin() {
  const setSession = useAuthStore((s) => s.setSession);
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async (credentials: LoginRequest) => {
      const tokens = await api.post<TokenResponse>('/auth/login', credentials, {
        skipAuthRetry: true,
      });
      api.setAccessToken(tokens.access_token);
      const user = await api.get<CurrentUser>('/auth/me');
      return { tokens, user };
    },
    onSuccess: ({ tokens, user }) => {
      setSession(user, tokens.access_token);
      void queryClient.invalidateQueries();
      toast.success(`Welcome back, ${user.full_name || user.username}`);
    },
    // The login form shows the failure in its own alert, next to the fields it
    // concerns. A toast as well is noise — and for `mfa_required`, which is a
    // prompt rather than an error, it was actively misleading.
    meta: { silentError: true },
  });
}

export function useLogout() {
  const clearSession = useAuthStore((s) => s.clearSession);
  const queryClient = useQueryClient();

  // The variable type is stated explicitly: a defaulted parameter would make
  // TanStack Query infer `void`, and `mutate(true)` would then not typecheck.
  return useMutation<MessageResponse, Error, boolean>({
    mutationFn: (allSessions) =>
      api.post<MessageResponse>('/auth/logout', undefined, { params: { all_sessions: allSessions } }),
    // Always clear locally, even if the server call failed. A user who clicked
    // "sign out" must end up signed out regardless of network conditions.
    onSettled: () => {
      clearSession();
      queryClient.clear();
    },
    onSuccess: () => toast.success('Signed out'),
  });
}

export function useCurrentUser() {
  const user = useAuthStore((s) => s.user);
  return useQuery({
    queryKey: queryKeys.auth.me(),
    queryFn: () => api.get<CurrentUser>('/auth/me'),
    enabled: Boolean(user),
    initialData: user ?? undefined,
    staleTime: 60_000,
  });
}

export function useSessions() {
  return useQuery({
    queryKey: queryKeys.auth.sessions(),
    queryFn: () => api.get<SessionInfo[]>('/auth/sessions'),
  });
}

export function useRevokeSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) => api.delete<MessageResponse>(`/auth/sessions/${sessionId}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.auth.sessions() });
      toast.success('Session revoked');
    },
  });
}

export function usePermissionMatrix() {
  return useQuery({
    queryKey: queryKeys.auth.permissions(),
    queryFn: () => api.get<PermissionMatrix>('/auth/permissions'),
    staleTime: Infinity, // the matrix is compile-time data on the server
  });
}

export function useChangePassword() {
  return useMutation({
    mutationFn: (input: { current_password: string; new_password: string }) =>
      api.post<MessageResponse>('/auth/change-password', input),
    onSuccess: (result) => toast.success(result.message, result.detail ?? undefined),
  });
}

/** Permission check bound to the current user's resolved grants. */
export function usePermission(): {
  can: (permission: string) => boolean;
  canAny: (permissions: string[]) => boolean;
  isAdmin: boolean;
} {
  const can = useAuthStore((s) => s.can);
  const canAny = useAuthStore((s) => s.canAny);
  const user = useAuthStore((s) => s.user);

  return {
    can: useCallback((permission: string) => can(permission), [can]),
    canAny: useCallback((permissions: string[]) => canAny(permissions), [canAny]),
    isAdmin: Boolean(user?.is_superuser || user?.role === 'administrator'),
  };
}
