// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * A minimal server-sent-events client.
 *
 * **Not `EventSource`.** The browser's built-in client cannot set an
 * `Authorization` header, so using it would force the token into a query
 * string — which `RequestContextMiddleware` logs as `path`, putting an access
 * token into our own logs, nginx's, and any `Referer` — or force a second,
 * cookie-based auth path into existence. Neither is acceptable for one feature
 * (ADR-0055). `fetch` plus a ~60-line line parser avoids both.
 *
 * The trade is that reconnection is ours to implement. That is fine: the
 * built-in retry is a fixed delay with no backoff and no jitter, which turns a
 * backend restart into a synchronised stampede.
 */

import { apiPrefix } from './api-client';

export interface SseEvent {
  type: string;
  resource_type?: string;
  resource_id?: string;
  owner_id?: string;
  lab_id?: string;
  sequence?: number;
  [key: string]: unknown;
}

export type SseStatus = 'connecting' | 'live' | 'reconnecting';

export interface SseOptions {
  onEvent: (event: SseEvent) => void;
  onStatus?: (status: SseStatus) => void;
  /** Bearer token, read fresh on each reconnect so a refreshed one is used. */
  getToken: () => string | null;
  signal: AbortSignal;
}

/** Backoff between reconnect attempts, in ms. Jittered, capped at 30s. */
function backoff(attempt: number): number {
  const base = Math.min(1000 * 2 ** attempt, 30_000);
  // Full jitter. Without it every client reconnects on the same tick after a
  // backend restart and the first request each one makes arrives together.
  return Math.round(base * (0.5 + Math.random() * 0.5));
}

/**
 * Parse an SSE byte stream into events.
 *
 * Frames are separated by a blank line and a frame can be split across chunk
 * boundaries, so the buffer is carried between reads. Lines beginning with `:`
 * are comments — the server's heartbeat — and are dropped rather than parsed,
 * because a heartbeat must not invalidate anything.
 */
export function parseFrames(buffer: string): { events: SseEvent[]; rest: string } {
  const events: SseEvent[] = [];
  // Only complete frames. A trailing partial stays in `rest` for the next read.
  const parts = buffer.split('\n\n');
  const rest = parts.pop() ?? '';

  for (const frame of parts) {
    const data = frame
      .split('\n')
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trim())
      .join('');
    if (!data) continue;
    try {
      events.push(JSON.parse(data) as SseEvent);
    } catch {
      // A malformed frame is dropped rather than killing the stream. The next
      // frame is independent, and a stream that dies on one bad byte is worse
      // than one that misses an invalidation the fallback poll will catch.
    }
  }

  return { events, rest };
}

/**
 * Connect and keep reconnecting until the signal aborts.
 *
 * Resolves only when the caller aborts, so it is fire-and-forget.
 */
export async function connectEventStream(options: SseOptions): Promise<void> {
  const { onEvent, onStatus, getToken, signal } = options;
  let attempt = 0;

  while (!signal.aborted) {
    onStatus?.(attempt === 0 ? 'connecting' : 'reconnecting');
    try {
      const token = getToken();
      const response = await fetch(`${apiPrefix}/events/stream`, {
        headers: {
          Accept: 'text/event-stream',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        signal,
      });

      if (!response.ok || !response.body) {
        throw new Error(`stream responded ${response.status}`);
      }

      onStatus?.('live');
      attempt = 0;

      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = '';
      while (!signal.aborted) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += value;
        const { events, rest } = parseFrames(buffer);
        buffer = rest;
        for (const event of events) onEvent(event);
      }
    } catch {
      // Every failure is the same failure from here: the stream is gone and we
      // try again. Distinguishing them would not change what we do.
    }

    if (signal.aborted) break;
    onStatus?.('reconnecting');
    await new Promise((resolve) => setTimeout(resolve, backoff(attempt)));
    attempt += 1;
  }
}
