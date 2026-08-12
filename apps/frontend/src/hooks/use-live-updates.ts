// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Turn server events into cache invalidations.
 *
 * The server sends **what changed**, never what it changed to (ADR-0055). This
 * maps a resource type to the query keys that display it and lets react-query
 * refetch through the REST endpoint the client was already authorised to call.
 *
 * The fallback poll stays. A stream can be blocked by a proxy, refused by a
 * corporate middlebox, or simply not reach a separate worker process — and a UI
 * that silently stops updating is worse than one that updates slowly. Live
 * updates make the poll *feel* unnecessary; they do not make it removable.
 */

import { useEffect } from 'react';
import { useQueryClient, type QueryClient } from '@tanstack/react-query';
import { create } from 'zustand';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { connectEventStream, type SseEvent, type SseStatus } from '@/lib/sse';

/**
 * Connection status, in a store rather than returned state.
 *
 * The subscription is opened once at the app root, but the indicator that
 * shows it lives in the `Topbar`. Threading the value down would mean either
 * lifting the whole subscription into a context provider or re-rendering the
 * router on every status change.
 */
export const useLiveStatusStore = create<{
  status: SseStatus | 'off';
  setStatus: (status: SseStatus | 'off') => void;
}>((set) => ({
  status: 'connecting',
  setStatus: (status) => set({ status }),
}));

/** Read-only accessor for components that only display the status. */
export function useLiveStatus(): SseStatus | 'off' {
  return useLiveStatusStore((state) => state.status);
}

/**
 * Which cache subtrees a change to each resource type affects.
 *
 * Deliberately coarse. Invalidating a whole subtree costs one refetch of data
 * the user is already looking at; missing an invalidation shows them something
 * stale and wrong. The dashboard is included almost everywhere because it
 * aggregates nearly everything.
 */
const AFFECTED: Record<string, () => readonly unknown[][]> = {
  lab: () => [[...queryKeys.labs.all], [...queryKeys.dashboard.all], [...queryKeys.containers.all]],
  snapshot: () => [[...queryKeys.labs.all]],
  container: () => [[...queryKeys.containers.all], [...queryKeys.dashboard.all]],
  image_build: () => [[...queryKeys.docker.all]],
  network: () => [[...queryKeys.networks.all], [...queryKeys.dashboard.all]],
  user: () => [[...queryKeys.users.all]],
  team: () => [[...queryKeys.teams.all]],
  engagement: () => [[...queryKeys.engagements.all], [...queryKeys.dashboard.all]],
  finding: () => [[...queryKeys.engagements.all], [...queryKeys.findings.all]],
  report: () => [[...queryKeys.reports.all]],
  webhook: () => [[...queryKeys.webhooks.all]],
  storage_object: () => [[...queryKeys.storage.all]],
};

export function applyEvent(client: QueryClient, event: SseEvent): void {
  // The server dropped events for a slow reader. The specific misses are
  // unknowable, so refetch everything rather than trust a partial cache.
  if (event.type === 'resync') {
    void client.invalidateQueries();
    return;
  }

  // Connection lifecycle frames, not changes.
  if (event.type === 'connected' || event.type === 'reconnect') return;

  const affected = event.resource_type ? AFFECTED[event.resource_type] : undefined;
  if (affected) {
    for (const key of affected()) void client.invalidateQueries({ queryKey: key });
    return;
  }

  // An unmapped resource type is a new feature the client has not been taught
  // about. Refreshing the activity feed is the cheap, always-correct response —
  // silently ignoring it would make the stream quietly lossy as the API grows.
  void client.invalidateQueries({ queryKey: [...queryKeys.dashboard.all] });
}

/**
 * Subscribe for the lifetime of the app.
 *
 * Returns the connection status so the shell can show live / reconnecting
 * rather than leaving the user guessing whether the page is current.
 */
export function useLiveUpdates({ enabled = true } = {}): void {
  // Stable for the app's lifetime — `App` memoises the client and passes it
  // through context — so listing it as a dependency does not re-open the
  // stream. A ref would keep it out of the dependency array but has to be
  // written during render to stay current, which is exactly what
  // `react-hooks/refs` (correctly) forbids.
  const client = useQueryClient();
  const setStatus = useLiveStatusStore((state) => state.setStatus);

  useEffect(() => {
    if (!enabled) {
      setStatus('off');
      return;
    }
    const controller = new AbortController();

    void connectEventStream({
      signal: controller.signal,
      // Read per reconnect, not captured: after a token refresh the old one
      // would 401 and the stream would reconnect forever against a stale value.
      getToken: () => api.getAccessToken(),
      onStatus: setStatus,
      onEvent: (event) => applyEvent(client, event),
    });

    return () => controller.abort();
  }, [enabled, client, setStatus]);
}
