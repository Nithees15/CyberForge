// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Image builds and their streaming logs. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  BuildContextFile,
  ImageBuild,
  ImageBuildDetail,
  ImageBuildLog,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast } from '@/lib/stores';

export interface ImageBuildInput {
  reference: string;
  dockerfile: string;
  files?: BuildContextFile[];
  build_args?: Record<string, string>;
}

export function useImageBuilds() {
  return useQuery({
    queryKey: queryKeys.docker.builds(),
    queryFn: () => api.get<ImageBuild[]>('/images/builds'),
  });
}

export function useImageBuild(buildId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.docker.build(buildId ?? ''),
    queryFn: () => api.get<ImageBuildDetail>(`/images/builds/${buildId}`),
    enabled: Boolean(buildId),
  });
}

export function useCreateImageBuild() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: ImageBuildInput) => api.post<ImageBuild>('/images/build', input),
    onSuccess: (build) => {
      void client.invalidateQueries({ queryKey: queryKeys.docker.builds() });
      toast.info('Build queued', `Building ${build.reference}. This can take a few minutes.`);
    },
  });
}

/**
 * Follow a build's log.
 *
 * Polls `GET /images/builds/{id}/log?offset=` and accumulates. Byte offsets,
 * not line numbers: the log is appended to while being read, so a line cursor
 * breaks the moment a partial line is flushed.
 *
 * Polling rather than streaming is deliberate for now. When SSE lands the same
 * endpoint is driven by an event instead and only this hook changes.
 */
export function useBuildLog(buildId: string | undefined, { enabled = true } = {}) {
  const [text, setText] = useState('');
  const [status, setStatus] = useState<ImageBuildLog['status'] | null>(null);
  const [complete, setComplete] = useState(false);

  // Refs, not state: the polling effect reads them and must not restart when
  // they change, or every chunk would cancel the timer that fetched it.
  const offsetRef = useRef(0);
  const inFlight = useRef(false);

  // A new build starts from zero. Without this the previous build's log stays
  // on screen and the new chunks append to it — the same stale-element class
  // as navigating between two containers and seeing the first one's history.
  useEffect(() => {
    offsetRef.current = 0;
    setText('');
    setStatus(null);
    setComplete(false);
  }, [buildId]);

  const poll = useCallback(async () => {
    if (!buildId || inFlight.current) return;
    inFlight.current = true;
    try {
      const page = await api.get<ImageBuildLog>(`/images/builds/${buildId}/log`, {
        offset: offsetRef.current,
      });
      // A server-side truncation or restart would move `offset` backwards.
      // Splicing two unrelated regions together would silently corrupt the log,
      // so reset instead.
      if (page.offset !== offsetRef.current) {
        setText(page.chunk);
      } else if (page.chunk) {
        setText((previous) => previous + page.chunk);
      }
      offsetRef.current = page.next_offset;
      setStatus(page.status);
      setComplete(page.complete);
    } catch {
      // Transient: the next tick retries. A toast per failed poll during a
      // twenty-minute build would be unusable.
    } finally {
      inFlight.current = false;
    }
  }, [buildId]);

  useEffect(() => {
    if (!buildId || !enabled || complete) return;
    void poll();
    const timer = setInterval(() => void poll(), 1000);
    return () => clearInterval(timer);
  }, [buildId, enabled, complete, poll]);

  return { text, status, complete, lines: text ? text.split('\n') : [] };
}
