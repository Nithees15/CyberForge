// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Container command console.
 *
 * Deliberately a *command runner*, not a shell emulator. The API runs one
 * non-interactive command and returns its captured output (ADR-0023) — there is
 * no TTY stream in v1, so presenting a blinking cursor would imply a session
 * that does not exist. Each entry here is one request, one response, with its
 * exit code and duration shown.
 *
 * This is remote code execution inside a lab container. The server requires
 * `CYBERFORGE_DOCKER_EXEC_ENABLED`, the `container:exec` permission, and audits
 * every command line; the console repeats that so nobody uses it unaware.
 */

import { useEffect, useRef, useState } from 'react';
import { CornerDownLeft, Paperclip, ShieldAlert, Trash2 } from 'lucide-react';
import type { ExecResult } from '@cyberforge/shared-types';

import { Badge, Button, Card, CardBody, CardHeader, CardTitle, Input } from '@/components/ui';
import { CaptureEvidenceModal } from '@/components/containers/CaptureEvidenceModal';
import { useExec } from '@/hooks/use-control';
import { useSystemInfo } from '@/hooks/use-platform';
import { ApiError } from '@/lib/api-client';

interface Entry {
  command: string;
  result?: ExecResult;
  error?: string;
  at: number;
}

/**
 * Split a command line into argv.
 *
 * Honours single and double quotes so paths with spaces work. Deliberately not
 * a shell: there is no globbing, no pipes, no substitution — those need a shell
 * inside the container, which you get by running `sh -c '...'` explicitly.
 */
export function tokenize(line: string): string[] {
  const tokens: string[] = [];
  let current = '';
  let quote: '"' | "'" | null = null;

  for (const char of line) {
    if (quote) {
      if (char === quote) quote = null;
      else current += char;
    } else if (char === '"' || char === "'") {
      quote = char;
    } else if (/\s/.test(char)) {
      if (current) {
        tokens.push(current);
        current = '';
      }
    } else {
      current += char;
    }
  }
  if (current) tokens.push(current);
  return tokens;
}

const PRESETS = [
  { label: 'id', command: 'id' },
  { label: 'processes', command: 'ps aux' },
  { label: 'listening ports', command: "sh -c 'netstat -tlnp 2>/dev/null || ss -tlnp'" },
  { label: 'disk', command: 'df -h' },
  { label: 'env', command: 'env' },
];

export function ExecConsole({
  containerId,
  containerName,
  running,
}: {
  containerId: string;
  containerName: string;
  running: boolean;
}) {
  const exec = useExec(containerId);
  // Pre-flight. The server publishes this flag on `/system/info`, but the
  // console used to render fully enabled regardless — so with exec disabled a
  // user typed a command, pressed Run, and only then learned it was switched
  // off, via a 409 that also fired a global toast.
  const { data: system } = useSystemInfo();
  const execEnabled = system?.features?.['docker_exec'] !== false;
  const canRun = running && execEnabled;

  const [entries, setEntries] = useState<Entry[]>([]);
  const [line, setLine] = useState('');
  const [history, setHistory] = useState<string[]>([]);
  const [historyIndex, setHistoryIndex] = useState(-1);
  const [capturing, setCapturing] = useState(false);
  const outputRef = useRef<HTMLDivElement>(null);

  /**
   * The session as a transcript.
   *
   * Includes the exit code and the container, because evidence that shows
   * output without showing which command produced it, where, or whether it
   * succeeded is not evidence anyone can act on later.
   */
  const transcript = () =>
    entries
      .map((entry) => {
        const lines = [`$ ${entry.command}`];
        if (entry.result?.stdout) lines.push(entry.result.stdout.trimEnd());
        if (entry.result?.stderr) lines.push(entry.result.stderr.trimEnd());
        if (entry.error) lines.push(entry.error);
        if (entry.result) lines.push(`# exit ${entry.result.exit_code}`);
        return lines.join('\n');
      })
      .join('\n\n');

  useEffect(() => {
    const node = outputRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [entries]);

  const run = (raw: string) => {
    const command = tokenize(raw);
    if (command.length === 0) return;

    setHistory((current) => [raw, ...current.filter((item) => item !== raw)].slice(0, 50));
    setHistoryIndex(-1);
    setLine('');

    exec.mutate(
      { command },
      {
        onSuccess: (result) =>
          setEntries((current) => [...current, { command: raw, result, at: Date.now() }]),
        onError: (error: unknown) =>
          setEntries((current) => [
            ...current,
            {
              command: raw,
              error:
                error instanceof ApiError && error.isConflict
                  ? 'Command execution is disabled. Set CYBERFORGE_DOCKER_EXEC_ENABLED=true and restart the backend.'
                  : error instanceof Error
                    ? error.message
                    : 'Execution failed',
              at: Date.now(),
            },
          ]),
      },
    );
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Console</CardTitle>
        <div className="flex items-center gap-2">
          {entries.length > 0 && (
            <>
              <Button
                size="sm"
                variant="ghost"
                leftIcon={<Paperclip className="h-3.5 w-3.5" />}
                onClick={() => setCapturing(true)}
              >
                Attach as evidence
              </Button>
              <Button
                size="sm"
                variant="ghost"
                leftIcon={<Trash2 className="h-3.5 w-3.5" />}
                onClick={() => setEntries([])}
              >
                Clear
              </Button>
            </>
          )}
        </div>
      </CardHeader>

      <CardBody className="space-y-3">
        <div className="flex gap-2 rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>
            This runs code inside <strong>{containerName}</strong>. Every command is written to the
            audit trail. One command per request — there is no shell session, so use{' '}
            <code className="font-mono">sh -c &apos;…&apos;</code> for pipes or globs.
          </span>
        </div>

        {!execEnabled && (
          <p
            role="alert"
            className="rounded-lg border border-subtle px-3 py-2 text-xs text-muted"
          >
            Command execution is disabled on this server. Set{' '}
            <code className="font-mono">CYBERFORGE_DOCKER_EXEC_ENABLED=true</code> and restart the
            backend to enable it.
          </p>
        )}

        {execEnabled && !running && (
          <p className="rounded-lg border border-subtle px-3 py-2 text-xs text-faint">
            The container is not running. Start it before running commands.
          </p>
        )}

        <div
          ref={outputRef}
          className="h-80 overflow-auto rounded-lg border border-subtle bg-black/40 p-3 font-mono text-xs"
        >
          {entries.length === 0 ? (
            <p className="text-faint">No commands run yet.</p>
          ) : (
            entries.map((entry) => (
              <div key={entry.at} className="mb-3 last:mb-0">
                <div className="flex items-center gap-2">
                  <span className="text-accent">$</span>
                  <span className="break-all">{entry.command}</span>
                  {entry.result && (
                    <span className="ml-auto flex shrink-0 items-center gap-2">
                      <Badge tone={entry.result.exit_code === 0 ? 'success' : 'danger'}>
                        exit {entry.result.exit_code}
                      </Badge>
                      <span className="text-faint">{entry.result.duration_ms} ms</span>
                    </span>
                  )}
                </div>

                {entry.error && <p className="mt-1 text-danger">{entry.error}</p>}
                {entry.result?.stdout && (
                  <pre className="mt-1 whitespace-pre-wrap break-all text-muted">
                    {entry.result.stdout}
                  </pre>
                )}
                {entry.result?.stderr && (
                  <pre className="mt-1 whitespace-pre-wrap break-all text-danger">
                    {entry.result.stderr}
                  </pre>
                )}
                {entry.result?.truncated && (
                  <p className="mt-1 text-faint">Output truncated by the server.</p>
                )}
              </div>
            ))
          )}
        </div>

        <form
          className="flex gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            run(line);
          }}
        >
          <Input
            aria-label="Command"
            className="flex-1 font-mono text-xs"
            placeholder="ls -la /"
            value={line}
            disabled={!canRun}
            onChange={(event) => setLine(event.target.value)}
            onKeyDown={(event) => {
              // Up/down walk the history, as a shell would.
              if (event.key === 'ArrowUp') {
                event.preventDefault();
                const next = Math.min(historyIndex + 1, history.length - 1);
                if (next >= 0 && history[next] !== undefined) {
                  setHistoryIndex(next);
                  setLine(history[next]);
                }
              } else if (event.key === 'ArrowDown') {
                event.preventDefault();
                // Clamped at -1 (the empty prompt). Without the clamp a second
                // ArrowDown drove the index to -2, and ArrowUp then computed
                // -1 — which fails the `>= 0` guard above, so history recall
                // stopped working for the rest of the session.
                const next = Math.max(historyIndex - 1, -1);
                setHistoryIndex(next);
                setLine(next >= 0 ? (history[next] ?? '') : '');
              }
            }}
          />
          <Button
            type="submit"
            variant="primary"
            loading={exec.isPending}
            disabled={!canRun || !line.trim()}
            leftIcon={<CornerDownLeft className="h-4 w-4" />}
          >
            Run
          </Button>
        </form>

        <div className="flex flex-wrap gap-1.5">
          {PRESETS.map((preset) => (
            <button
              key={preset.label}
              type="button"
              disabled={!canRun}
              onClick={() => setLine(preset.command)}
              className="rounded-md border border-subtle px-2 py-1 text-xs text-muted transition-colors hover:border-accent/40 hover:text-content disabled:opacity-50"
            >
              {preset.label}
            </button>
          ))}
        </div>
      </CardBody>

      <CaptureEvidenceModal
        open={capturing}
        onClose={() => setCapturing(false)}
        content={transcript()}
        defaultCaption={`Console output from ${containerName}`}
      />
    </Card>
  );
}
