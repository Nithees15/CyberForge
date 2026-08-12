// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { useEffect, useMemo } from 'react';
import { RouterProvider } from 'react-router-dom';
import { QueryClientProvider } from '@tanstack/react-query';
import type { CyberForgeHost } from '@cyberforge/plugin-sdk';

import { ErrorBoundary } from '@/components/layout/ErrorBoundary';
import { Toaster } from '@/components/layout/Toaster';
import { useSessionBootstrap } from '@/hooks/use-auth';
import { useLiveUpdates } from '@/hooks/use-live-updates';
import { useSystemInfo } from '@/hooks/use-platform';
import { api } from '@/lib/api-client';
import { createQueryClient } from '@/lib/query-client';
import { toast, useAuthStore, useThemeStore } from '@/lib/stores';

import { router } from './routes';

/**
 * Publish the plugin host runtime on `window.__CYBERFORGE__`.
 *
 * Plugin frontend bundles reach the API through this object, so they never
 * handle a token themselves and automatically inherit refresh, CSRF and error
 * shaping. Deliberately narrow — no query client, no router internals, no auth
 * store — so a plugin cannot corrupt host state.
 */
function usePluginHost(): void {
  const user = useAuthStore((s) => s.user);
  const can = useAuthStore((s) => s.can);
  const theme = useThemeStore((s) => s.theme);
  const { data: system } = useSystemInfo();

  const host = useMemo<CyberForgeHost>(
    () => ({
      version: system?.version ?? '1.0.0',
      apiBaseUrl: '/api/v1',
      api: {
        get: (path, params) => api.get(path, params),
        post: (path, body) => api.post(path, body),
        patch: (path, body) => api.patch(path, body),
        put: (path, body) => api.put(path, body),
        delete: (path, params) => api.delete(path, params),
      },
      toast: {
        success: toast.success,
        error: toast.error,
        warning: toast.warning,
        info: toast.info,
      },
      navigate: {
        push: (path: string) => void router.navigate(path),
        back: () => window.history.back(),
      },
      user,
      can,
      system: system ?? null,
      theme,
    }),
    [user, can, system, theme],
  );

  useEffect(() => {
    window.__CYBERFORGE__ = host;
    return () => {
      delete window.__CYBERFORGE__;
    };
  }, [host]);
}

function AppInner() {
  useSessionBootstrap();
  usePluginHost();

  // Subscribed here rather than per page, so a change to a lab reaches whatever
  // view happens to be open. Gated on being signed in: the stream needs a
  // bearer token, and opening it on the login page produces a 401 reconnect
  // loop for nobody's benefit.
  const signedIn = useAuthStore((state) => Boolean(state.user));
  useLiveUpdates({ enabled: signedIn });

  return <RouterProvider router={router} />;
}

export function App() {
  // One client for the application's lifetime. Creating it inside the component
  // body without useMemo would discard the entire cache on every render.
  const queryClient = useMemo(() => createQueryClient(), []);

  return (
    <ErrorBoundary boundary="root">
      <QueryClientProvider client={queryClient}>
        <AppInner />
        <Toaster />
      </QueryClientProvider>
    </ErrorBoundary>
  );
}
