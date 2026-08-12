// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The SSE frame parser and the event → invalidation mapping.
 *
 * The parser is hand-written because `EventSource` cannot carry an
 * `Authorization` header, so these are the cases the browser would otherwise
 * have handled: split frames, comments, multi-line data, and garbage.
 */

import { QueryClient } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';

import { applyEvent } from '@/hooks/use-live-updates';
import { parseFrames } from './sse';

describe('parseFrames', () => {
  it('parses one complete frame', () => {
    const { events, rest } = parseFrames('data: {"type":"lab.started"}\n\n');

    expect(events).toEqual([{ type: 'lab.started' }]);
    expect(rest).toBe('');
  });

  it('keeps a partial frame for the next read', () => {
    // A frame can be split across chunk boundaries; parsing the fragment would
    // drop the event entirely.
    const { events, rest } = parseFrames('data: {"type":"a"}\n\ndata: {"typ');

    expect(events).toEqual([{ type: 'a' }]);
    expect(rest).toBe('data: {"typ');
  });

  it('reassembles a frame split across two reads', () => {
    const first = parseFrames('data: {"type":"la');
    const second = parseFrames(first.rest + 'b.started"}\n\n');

    expect(first.events).toEqual([]);
    expect(second.events).toEqual([{ type: 'lab.started' }]);
  });

  it('ignores comment lines', () => {
    // The server's heartbeat. A heartbeat must not invalidate anything.
    const { events } = parseFrames(': keep-alive\n\ndata: {"type":"a"}\n\n');

    expect(events).toEqual([{ type: 'a' }]);
  });

  it('joins multi-line data fields', () => {
    const { events } = parseFrames('data: {"type":\ndata: "a"}\n\n');

    expect(events).toEqual([{ type: 'a' }]);
  });

  it('drops a malformed frame without killing the stream', () => {
    // A stream that dies on one bad byte is worse than one that misses an
    // invalidation the fallback poll will catch.
    const { events } = parseFrames('data: not json\n\ndata: {"type":"a"}\n\n');

    expect(events).toEqual([{ type: 'a' }]);
  });

  it('parses several frames from one chunk', () => {
    const { events } = parseFrames('data: {"type":"a"}\n\ndata: {"type":"b"}\n\n');

    expect(events.map((e) => e.type)).toEqual(['a', 'b']);
  });
});

describe('applyEvent', () => {
  function client() {
    const instance = new QueryClient();
    return { instance, spy: vi.spyOn(instance, 'invalidateQueries') };
  }

  it('invalidates the lab subtree for a lab change', () => {
    const { instance, spy } = client();

    applyEvent(instance, { type: 'lab.started', resource_type: 'lab', resource_id: 'l1' });

    expect(spy).toHaveBeenCalledWith({ queryKey: ['labs'] });
  });

  it('refetches everything on resync', () => {
    // The server dropped events for a slow reader; the specific misses are
    // unknowable, so a partial cache cannot be trusted.
    const { instance, spy } = client();

    applyEvent(instance, { type: 'resync' });

    expect(spy).toHaveBeenCalledWith();
  });

  it('does nothing for connection lifecycle frames', () => {
    const { instance, spy } = client();

    applyEvent(instance, { type: 'connected' });
    applyEvent(instance, { type: 'reconnect' });

    expect(spy).not.toHaveBeenCalled();
  });

  it('falls back to the dashboard for an unmapped resource type', () => {
    // A new API resource the client has not been taught about. Ignoring it
    // would make the stream quietly lossy as the API grows.
    const { instance, spy } = client();

    applyEvent(instance, { type: 'widget.created', resource_type: 'widget' });

    expect(spy).toHaveBeenCalledWith({ queryKey: ['dashboard'] });
  });

  it('invalidates containers as well as labs when a lab changes', () => {
    // A lab start creates containers; showing the lab as running with an empty
    // container list is the stale-state this exists to prevent.
    const { instance, spy } = client();

    applyEvent(instance, { type: 'lab.started', resource_type: 'lab' });

    expect(spy).toHaveBeenCalledWith({ queryKey: ['containers'] });
  });
});
