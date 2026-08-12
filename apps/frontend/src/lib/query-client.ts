// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** TanStack Query configuration. */

import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query';

import { ApiError } from './api-client';
import { toast } from './stores';

/**
 * Retry policy.
 *
 * Client errors (4xx) are never retried — a 403 will still be a 403 on the
 * third attempt, and retrying a 429 actively makes the situation worse. Only
 * transient network and server failures get a second chance.
 */
function shouldRetry(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError) {
    if (error.status >= 400 && error.status < 500) return false;
    if (error.status === 0) return failureCount < 2; // network blip
  }
  return failureCount < 2;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: shouldRetry,
        retryDelay: (attempt) => Math.min(1000 * 2 ** attempt, 8000),
        // 30s stale time: the platform's data changes on human timescales, and
        // refetching on every mount would hammer the API for no visible gain.
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        refetchOnWindowFocus: false,
        refetchOnReconnect: true,
      },
      mutations: {
        retry: false, // never silently repeat a side effect
      },
    },

    queryCache: new QueryCache({
      onError: (error, query) => {
        // Only surface background-refetch failures once data already exists;
        // a first-load failure is rendered inline by the component instead.
        if (query.state.data === undefined) return;
        if (error instanceof ApiError && error.isUnauthenticated) return;
        toast.error('Could not refresh data', error instanceof Error ? error.message : undefined);
      },
    }),

    mutationCache: new MutationCache({
      /**
       * A *fallback*, not an additional handler.
       *
       * TanStack Query runs this alongside a mutation's own `onError`, not
       * instead of it — so sixteen hooks that toast their own failures were
       * producing two stacked, differently-worded toasts per failure, neither
       * of which auto-dismisses. Components that render the error inline (the
       * console, the login form) got a toast on top of that.
       *
       * Skipping mutations that declare their own handler makes exactly one
       * message appear, chosen by whichever layer knows the most about the
       * operation.
       */
      onError: (error, _variables, _context, mutation) => {
        // A hook-level handler already reports it.
        if (mutation.options.onError) return;
        // `meta.silentError` is for mutations whose *caller* renders the failure
        // inline — the exec console, the login form. Those pass `onError` to
        // `mutate()` per call, which never reaches `mutation.options`, so the
        // opt-out has to be declared rather than detected.
        if (mutation.meta?.['silentError'] === true) return;
        if (error instanceof ApiError) {
          // 401 is handled by the client's refresh flow; a toast would be noise.
          if (error.isUnauthenticated) return;
          if (error.isValidation) {
            const fields = Object.entries(error.fieldErrors);
            toast.error(
              'Check the form',
              fields.length
                ? fields.map(([field, message]) => `${field}: ${message}`).join('\n')
                : error.message,
            );
            return;
          }
          toast.error(error.problem.title || 'Request failed', error.message);
          return;
        }
        toast.error('Request failed', error instanceof Error ? error.message : undefined);
      },
    }),
  });
}
