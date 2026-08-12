// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Challenge, hint and scoreboard hooks. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  Challenge,
  CtfEvent,
  Hint,
  Scoreboard,
  SubmissionResult,
} from '@cyberforge/shared-types';

import { api } from '@/lib/api-client';
import { queryKeys } from '@/lib/query-keys';
import { toast } from '@/lib/stores';

export function useChallenges(eventId?: string) {
  return useQuery({
    queryKey: queryKeys.challenges.list(eventId),
    queryFn: () =>
      api.get<Challenge[]>('/challenges', eventId ? { event_id: eventId } : undefined),
  });
}

export function useHints(challengeId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.challenges.hints(challengeId ?? ''),
    queryFn: () => api.get<Hint[]>(`/challenges/${challengeId}/hints`),
    enabled: Boolean(challengeId),
  });
}

export function useScoreboard(eventId?: string) {
  return useQuery({
    queryKey: queryKeys.challenges.scoreboard(eventId),
    queryFn: () =>
      api.get<Scoreboard>('/challenges/scoreboard', eventId ? { event_id: eventId } : undefined),
    // Live updates invalidate this on a solve; the poll is the floor.
    refetchInterval: 30_000,
  });
}

export function useCtfEvents() {
  return useQuery({
    queryKey: queryKeys.challenges.events(),
    queryFn: () => api.get<CtfEvent[]>('/challenges/events'),
  });
}

/**
 * Submit a flag.
 *
 * The three-way toast mirrors the server's verdict, and — like the server — the
 * failure message never says how close a wrong answer was.
 */
export function useSubmitFlag(challengeId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (answer: string) =>
      api.post<SubmissionResult>(`/challenges/${challengeId}/submit`, { answer }),
    onSuccess: (result) => {
      if (result.correct && !result.already_solved) {
        toast.success('Solved', `+${result.points_awarded} points.`);
      } else if (result.already_solved) {
        toast.info('Already solved', 'You have this one.');
      } else {
        toast.warning('Not the flag', result.detail);
      }
      void client.invalidateQueries({ queryKey: queryKeys.challenges.all });
    },
  });
}

export function useUnlockHint(challengeId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (hintId: string) => api.post<Hint>(`/challenges/hints/${hintId}/unlock`, {}),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.challenges.hints(challengeId) });
      void client.invalidateQueries({ queryKey: queryKeys.challenges.scoreboard() });
    },
  });
}
