// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * An interactive shell in a lab container.
 *
 * **Why xterm.js and not something hand-rolled.** The repo's rule is to avoid a
 * dependency when a cheap *correct* substitute exists — a sparkline is 40 lines
 * of SVG. A VT100 emulator is not that: escape sequences, the alternate screen
 * buffer, scroll regions, wide characters, scrollback. `vim`, `top` and `less`
 * each break differently in a hand-rolled one, and ADR-0023 already concluded
 * that a subtly wrong terminal is worse than none (ADR-0059).
 *
 * `ExecConsole` stays. It is the right tool when exec is on but terminals are
 * off, and it is the more auditable path — one command, one recorded result.
 *
 * Lazy-loaded by the route splitting already in place, so the ~250 KB of
 * emulator is not in the initial bundle.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { FitAddon } from '@xterm/addon-fit';
import { Terminal as XTerm } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';

import { Badge, Button } from '@/components/ui';
import { api } from '@/lib/api-client';
import { toast } from '@/lib/stores';

/** Application close codes, mirroring `endpoints/terminals.py`. */
const CLOSE_REASONS: Record<number, string> = {
  4001: 'Closed after a period of inactivity.',
  4002: 'Closed at the maximum session length.',
  4003: 'The session ticket was rejected. Open a new terminal.',
  4004: 'The container could not provide a shell.',
};

interface TerminalTicket {
  id: string;
  ticket: string;
  websocket_path: string;
  rows: number;
  cols: number;
  records_input: boolean;
}

export interface TerminalProps {
  containerId: string;
  containerName?: string;
  /** Rendered when the server has terminals switched off. */
  disabledMessage?: string;
}

export function Terminal({ containerId, containerName, disabledMessage }: TerminalProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<XTerm | null>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const fitRef = useRef<FitAddon | null>(null);

  const [state, setState] = useState<'idle' | 'connecting' | 'open' | 'closed'>('idle');
  const [note, setNote] = useState<string | null>(null);
  const [recordsInput, setRecordsInput] = useState(false);

  const teardown = useCallback(() => {
    socketRef.current?.close();
    socketRef.current = null;
    termRef.current?.dispose();
    termRef.current = null;
    fitRef.current = null;
  }, []);

  // Disposal on unmount only. Without it the emulator, its canvas and the
  // socket outlive the page — the same stale-element class as a console
  // showing the previous container's history.
  useEffect(() => teardown, [teardown]);

  const connect = useCallback(async () => {
    if (!hostRef.current) return;
    setState('connecting');
    setNote(null);

    let ticket: TerminalTicket;
    try {
      // Everything is authorised here, over ordinary HTTP with the full
      // middleware stack. The socket only redeems what this returns.
      ticket = await api.post<TerminalTicket>('/terminals', { container_id: containerId });
    } catch (error) {
      setState('idle');
      toast.error('Could not open a terminal', (error as Error).message);
      return;
    }

    setRecordsInput(ticket.records_input);

    const term = new XTerm({
      convertEol: false,
      cursorBlink: true,
      fontSize: 13,
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
      // Reads correctly in both themes without a second stylesheet.
      theme: { background: '#0b0e14', foreground: '#c9d1d9', cursor: '#c9d1d9' },
      scrollback: 5000,
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(hostRef.current);
    fit.fit();
    termRef.current = term;
    fitRef.current = fit;

    const url = new URL(ticket.websocket_path, window.location.origin);
    url.protocol = url.protocol.replace('http', 'ws');
    const socket = new WebSocket(url.toString());
    socket.binaryType = 'arraybuffer';
    socketRef.current = socket;

    socket.onopen = () => {
      // The ticket travels in the first *message*, never the query string:
      // the server logs request paths, so a query parameter would put a
      // credential into the logs, into nginx's, and into any Referer.
      socket.send(JSON.stringify({ ticket: ticket.ticket }));
      socket.send(JSON.stringify({ type: 'resize', rows: term.rows, cols: term.cols }));
      setState('open');
      term.focus();
    };

    socket.onmessage = (event) => {
      if (event.data instanceof ArrayBuffer) term.write(new Uint8Array(event.data));
      else term.write(String(event.data));
    };

    // Keystrokes as binary, control messages as text. Separate frame types
    // mean a resize can never be typed into the shell by accident.
    term.onData((data) => {
      if (socket.readyState === WebSocket.OPEN) socket.send(new TextEncoder().encode(data));
    });

    term.onResize(({ rows, cols }) => {
      if (socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'resize', rows, cols }));
      }
    });

    socket.onclose = (event) => {
      setState('closed');
      setNote(
        CLOSE_REASONS[event.code] ??
          (event.reason ? `Session ended: ${event.reason}` : 'The session ended.'),
      );
      // Deliberately not reconnecting. A pty cannot be resumed — its process
      // is gone, its scrollback with it — so an automatic reconnect would hand
      // back a *different* shell that looks like the same one (ADR-0059).
      term.write('\r\n\x1b[2m— session ended —\x1b[0m\r\n');
    };
  }, [containerId]);

  // Refit on container resize. Without it the pty keeps its original geometry
  // and `top` and `vim` redraw into the wrong size.
  useEffect(() => {
    if (state !== 'open') return;
    const observer = new ResizeObserver(() => fitRef.current?.fit());
    if (hostRef.current) observer.observe(hostRef.current);
    return () => observer.disconnect();
  }, [state]);

  if (disabledMessage) {
    return (
      <div className="rounded-lg border border-subtle bg-surface-raised px-4 py-3">
        <p className="text-xs text-muted">{disabledMessage}</p>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={state === 'open' ? 'success' : state === 'closed' ? 'neutral' : 'warning'}>
          {state === 'open' ? 'connected' : state}
        </Badge>
        {containerName && <code className="font-mono text-xs text-faint">{containerName}</code>}
        {recordsInput && (
          // Stated where it happens, not only in settings: a recording of input
          // contains whatever is typed at an `su`, `ssh` or `mysql` prompt.
          <Badge tone="warning">keystrokes are being recorded</Badge>
        )}
        <div className="ml-auto">
          {state === 'idle' || state === 'closed' ? (
            <Button size="sm" variant="primary" onClick={() => void connect()}>
              {state === 'closed' ? 'New session' : 'Open a shell'}
            </Button>
          ) : (
            <Button size="sm" variant="secondary" onClick={teardown} disabled={state !== 'open'}>
              Disconnect
            </Button>
          )}
        </div>
      </div>

      {note && (
        <p role="status" className="text-xs text-muted">
          {note}
        </p>
      )}

      <div
        ref={hostRef}
        className="h-96 overflow-hidden rounded-lg border border-subtle bg-[#0b0e14] p-2"
        // A terminal is inherently a visual, interactive surface. Labelled so
        // it is at least announced, rather than read as an empty div.
        role="application"
        aria-label={`Terminal for ${containerName ?? containerId}`}
      />
    </div>
  );
}

export default Terminal;
