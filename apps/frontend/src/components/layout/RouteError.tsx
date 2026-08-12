// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The router's `errorElement`.
 *
 * This is not the same thing as `ErrorBoundary`. A React error boundary catches
 * errors thrown *while rendering its own subtree*; a router error — a lazy chunk
 * that 404s after a redeploy, a loader rejection, a thrown `Response` — is
 * raised by the router itself, outside that subtree, and is surfaced only
 * through `useRouteError`.
 *
 * `errorElement` was previously `<ErrorBoundary>{null}</ErrorBoundary>`, whose
 * `state.error` therefore stayed null forever, so it rendered its children —
 * literally `null`. Every router failure was a blank white page with no message
 * and no way back.
 */

import { isRouteErrorResponse, useRouteError } from 'react-router-dom';
import { AlertTriangle, Home, RotateCcw } from 'lucide-react';

import { Button } from '@/components/ui';

/** A message worth showing, without leaking internals in production. */
function describe(error: unknown): { title: string; detail: string } {
  if (isRouteErrorResponse(error)) {
    return {
      title: error.status === 404 ? 'Page not found' : `Request failed (${error.status})`,
      detail:
        error.status === 404
          ? 'That address does not match any page in CyberForge.'
          : (error.statusText || 'The router could not load this route.'),
    };
  }
  // A failed dynamic import is the common one after a redeploy: the old chunk
  // filename no longer exists, and a reload fixes it. Worth naming, because the
  // fix is not obvious from a generic message.
  const message = error instanceof Error ? error.message : String(error);
  if (/dynamically imported module|Importing a module script failed|Failed to fetch/i.test(message)) {
    return {
      title: 'This page could not be loaded',
      detail: 'The application was updated while this tab was open. Reloading will pick it up.',
    };
  }
  return { title: 'Something went wrong', detail: 'This route failed to load.' };
}

export function RouteError() {
  const error = useRouteError();
  const { title, detail } = describe(error);

  // Local-first: logged to the console, never shipped anywhere.
  console.error('[CyberForge] Route error', error);

  return (
    <div role="alert" className="flex min-h-screen items-center justify-center p-6">
      <div className="cf-panel max-w-lg p-8 text-center">
        <div className="mx-auto mb-5 flex h-12 w-12 items-center justify-center rounded-xl bg-danger-soft text-danger">
          <AlertTriangle className="h-6 w-6" aria-hidden />
        </div>
        <h1 className="text-base font-semibold">{title}</h1>
        <p className="mt-2 text-sm text-muted">{detail}</p>

        {import.meta.env.DEV && error instanceof Error && (
          <pre className="mt-4 max-h-48 overflow-auto rounded-lg border border-subtle bg-surface-raised p-3 text-left font-mono text-[0.6875rem] text-danger">
            {error.message}
            {error.stack ? `\n\n${error.stack}` : ''}
          </pre>
        )}

        <div className="mt-6 flex items-center justify-center gap-2">
          <Button
            variant="primary"
            leftIcon={<RotateCcw className="h-4 w-4" />}
            onClick={() => window.location.reload()}
          >
            Reload
          </Button>
          {/* A full navigation, not a client-side one: the router is the thing
              that just failed, so re-entering it is not a safe recovery. */}
          <Button
            variant="ghost"
            leftIcon={<Home className="h-4 w-4" />}
            onClick={() => {
              window.location.href = '/';
            }}
          >
            Go to the dashboard
          </Button>
        </div>
      </div>
    </div>
  );
}
