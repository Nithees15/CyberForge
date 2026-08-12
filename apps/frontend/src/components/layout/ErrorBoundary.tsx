// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Error boundary.
 *
 * A render error in one page must not blank the whole application. This catches
 * it, shows a recoverable panel, and — critically — shows the actual error in
 * development while hiding internals in production.
 */

import { Component, type ErrorInfo, type ReactNode } from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';

import { Button } from '@/components/ui';

interface Props {
  children: ReactNode;
  /** Rendered instead of the default panel when provided. */
  fallback?: (error: Error, reset: () => void) => ReactNode;
  /** Label used in the log line, so a boundary can be identified. */
  boundary?: string;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  override state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    // Logged to the console rather than shipped anywhere: CyberForge is
    // local-first and does not send telemetry off the machine.
    console.error(`[CyberForge] Render error in ${this.props.boundary ?? 'application'}`, error, info);
  }

  reset = (): void => this.setState({ error: null });

  override render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;
    if (this.props.fallback) return this.props.fallback(error, this.reset);

    return (
      <div role="alert" className="flex min-h-[50vh] items-center justify-center p-6">
        <div className="cf-panel max-w-lg p-8 text-center">
          <div className="mx-auto mb-5 flex h-12 w-12 items-center justify-center rounded-xl bg-danger-soft text-danger">
            <AlertTriangle className="h-6 w-6" aria-hidden />
          </div>
          <h1 className="text-base font-semibold">This section failed to render</h1>
          <p className="mt-2 text-sm text-muted">
            The rest of CyberForge is still working. You can retry this section, or navigate
            elsewhere and come back.
          </p>

          {import.meta.env.DEV && (
            <pre className="mt-4 max-h-48 overflow-auto rounded-lg border border-subtle bg-surface-raised p-3 text-left font-mono text-[0.6875rem] text-danger">
              {error.message}
              {error.stack ? `\n\n${error.stack}` : ''}
            </pre>
          )}

          <div className="mt-6 flex items-center justify-center gap-2">
            <Button variant="primary" leftIcon={<RotateCcw className="h-4 w-4" />} onClick={this.reset}>
              Retry
            </Button>
            <Button variant="ghost" onClick={() => window.location.reload()}>
              Reload page
            </Button>
          </div>
        </div>
      </div>
    );
  }
}
